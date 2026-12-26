"""Telegram video downloader bot.

Send a public video link, choose a quality or audio format, and receive the file.
Access is restricted to the Telegram user IDs in ALLOWED_USER_IDS.
Only download content you own or have permission to download.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import secrets
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    Update,
)
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, InvalidToken, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut
from telegram.ext import (
    AIORateLimiter,
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import downloader
from storage import ActiveRegistry, StorageManager, directory_size, free_disk_bytes
from config import Config, ConfigError, load_config
from downloader import Cancelled, DownloadProblem
from formats import DownloadOption, build_options, format_duration, human_size
from platforms import detect_platform
from security import RateLimiter, URLValidationError, extract_url, validate_url_async

logger = logging.getLogger("videobot")

START_TEXT = (
    "👋 <b>Welcome to your private video downloader!</b>\n\n"
    "Send me a link to a public video and I'll show you the available download options.\n\n"
    "<b>Supported:</b> YouTube &amp; Shorts, TikTok, Instagram, Facebook, X (Twitter), Reddit, "
    "Vimeo, Dailymotion, Pinterest, direct video links and many other sites supported by yt-dlp.\n\n"
    "⚖️ <b>Please only download content you own or have permission to download.</b> "
    "This bot only accesses publicly available content and does not bypass DRM, logins or "
    "other access restrictions.\n\n"
    "Send /help to see all commands."
)

HELP_TEXT = (
    "<b>How to use</b>\n"
    "1. Send a video link.\n"
    "2. Tap a quality (360p, 480p, 720p, 1080p, 4K) or an audio option (MP3, M4A).\n"
    "3. Wait for the progress updates. The file is sent here when it's ready.\n\n"
    "You can send several links; downloads run in parallel.\n\n"
    "<b>Commands</b>\n"
    "/start – welcome message\n"
    "/help – this help\n"
    "/cancel – cancel your running and queued downloads\n"
    "/status – show current downloads and limits\n\n"
    "⚖️ Only download content you own or have permission to download."
)


def is_authorized(user_id: int | None, allowed_user_ids: frozenset[int] | set[int]) -> bool:
    return user_id is not None and user_id in allowed_user_ids


def fits_size_limit(size_bytes: int, max_bytes: int) -> bool:
    return size_bytes <= max_bytes


def safe_filename(title: str, extension: str, max_length: int = 80) -> str:
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", title or "video").strip()
    name = re.sub(r"\s+", " ", name)[:max_length].strip() or "video"
    return f"{name}.{extension.lstrip('.')}"


def progress_bar(fraction: float, width: int = 12) -> str:
    fraction = max(0.0, min(1.0, fraction))
    filled = int(round(fraction * width))
    return "█" * filled + "░" * (width - filled)


def format_progress(d: dict[str, Any], title: str, option_label: str) -> str:
    head = f"⬇️ <b>{html.escape(title[:120])}</b>\n{html.escape(option_label)}\n\n"
    status = d.get("status")
    if status == "processing":
        return head + "⚙️ Converting with FFmpeg…"
    if status == "finished":
        return head + "⚙️ Download finished, processing…"
    downloaded = d.get("downloaded_bytes") or 0
    total = d.get("total_bytes") or d.get("total_bytes_estimate")
    speed = d.get("speed")
    eta = d.get("eta")
    lines = []
    if total:
        fraction = downloaded / total if total else 0
        lines.append(f"{progress_bar(fraction)} {fraction * 100:.1f}%")
        lines.append(f"{human_size(downloaded)} / {human_size(total)}")
    else:
        lines.append(f"Downloaded {human_size(downloaded)}")
    extra = []
    if speed:
        extra.append(f"{human_size(speed)}/s")
    if eta is not None:
        extra.append(f"ETA {format_duration(eta)}")
    if extra:
        lines.append(" · ".join(extra))
    return head + "\n".join(lines)


@dataclass
class PendingRequest:
    request_id: str
    user_id: int
    chat_id: int
    url: str
    title: str
    platform: str
    duration: float | None
    options: dict[str, DownloadOption]
    created: float = field(default_factory=time.time)


@dataclass
class Job:
    job_id: str
    user_id: int
    title: str
    option_label: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    directory: Path | None = None
    state: str = "queued"


class ProgressReporter:
    """Forwards yt-dlp progress (from a worker thread) to Telegram, throttled."""

    def __init__(self, loop: asyncio.AbstractEventLoop, bot: Any, chat_id: int, message_id: int,
                 title: str, option_label: str, interval: float) -> None:
        self.loop = loop
        self.bot = bot
        self.chat_id = chat_id
        self.message_id = message_id
        self.title = title
        self.option_label = option_label
        self.interval = interval
        self.last_sent = 0.0
        self.last_text = ""
        self.lock = threading.Lock()
        self.closed = False

    def __call__(self, d: dict[str, Any]) -> None:
        now = time.monotonic()
        with self.lock:
            if self.closed:
                return
            status = d.get("status")
            if status == "downloading" and now - self.last_sent < self.interval:
                return
            if status not in ("downloading", "finished", "processing"):
                return
            if status in ("finished", "processing") and now - self.last_sent < 1.0:
                return
            text = format_progress(d, self.title, self.option_label)
            if text == self.last_text:
                return
            self.last_sent = now
            self.last_text = text
        try:
            asyncio.run_coroutine_threadsafe(self._edit(text), self.loop)
        except RuntimeError:
            pass

    async def _edit(self, text: str) -> None:
        if self.closed:
            return
        try:
            await self.bot.edit_message_text(
                chat_id=self.chat_id, message_id=self.message_id, text=text, parse_mode=ParseMode.HTML
            )
        except RetryAfter as exc:
            self.last_sent = time.monotonic() + float(getattr(exc, "retry_after", 5) or 5)
        except (BadRequest, TelegramError):
            pass

    def close(self) -> None:
        with self.lock:
            self.closed = True


async def telegram_retry(func: Any, *args: Any, attempts: int = 3, **kwargs: Any) -> Any:
    """Call a Telegram API method, retrying on temporary network errors."""
    delay = 2.0
    for attempt in range(1, attempts + 1):
        try:
            return await func(*args, **kwargs)
        except RetryAfter as exc:
            if attempt == attempts:
                raise
            wait = float(getattr(exc, "retry_after", delay) or delay)
            await asyncio.sleep(min(wait + 0.5, 60))
        except (TimedOut, NetworkError) as exc:
            if isinstance(exc, BadRequest) or attempt == attempts:
                raise
            logger.warning("Telegram network error (%s), retry %d/%d", exc, attempt, attempts)
            await asyncio.sleep(delay)
            delay *= 2


class VideoBot:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.semaphore = asyncio.Semaphore(config.max_concurrent_downloads)
        self.rate_limiter = RateLimiter(config.rate_limit_requests, config.rate_limit_window_seconds)
        self.pending: dict[str, PendingRequest] = {}
        self.jobs: dict[str, Job] = {}
        self.tasks: set[asyncio.Task[Any]] = set()
        self.registry = ActiveRegistry()
        self.storage = StorageManager(
            download_dir=config.download_dir.resolve(),
            max_storage_bytes=config.max_storage_mb * 1024 * 1024,
            min_free_disk_bytes=config.min_free_disk_mb * 1024 * 1024,
            stale_seconds=config.stale_file_minutes * 60,
            registry=self.registry,
        )
        self.started_at = time.time()

    # ----------------------------------------------------------------- helpers
    async def guard(self, update: Update) -> bool:
        """Return True if the sender is allowed to use the bot."""
        user = update.effective_user
        if is_authorized(user.id if user else None, self.config.allowed_user_ids):
            return True
        logger.warning(
            "Refused unauthorized access: user_id=%s username=%s",
            getattr(user, "id", None), getattr(user, "username", None),
        )
        text = "⛔ Sorry, this is a private bot and you are not authorized to use it."
        try:
            if update.callback_query:
                await update.callback_query.answer("Not authorized.", show_alert=True)
            elif update.effective_message:
                await update.effective_message.reply_text(text)
        except TelegramError:
            pass
        return False

    def user_job_count(self, user_id: int) -> int:
        return sum(1 for job in self.jobs.values() if job.user_id == user_id)

    def expire_pending(self) -> None:
        cutoff = time.time() - self.config.request_expiry_minutes * 60
        for key in [k for k, v in self.pending.items() if v.created < cutoff]:
            self.pending.pop(key, None)

    async def edit_status(self, bot: Any, chat_id: int, message_id: int, text: str) -> None:
        try:
            await telegram_retry(
                bot.edit_message_text, chat_id=chat_id, message_id=message_id,
                text=text, parse_mode=ParseMode.HTML,
            )
        except TelegramError as exc:
            logger.debug("Could not edit status message: %s", exc)

    # ---------------------------------------------------------------- commands
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self.guard(update):
            return
        await update.effective_message.reply_text(START_TEXT, parse_mode=ParseMode.HTML)

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self.guard(update):
            return
        await update.effective_message.reply_text(HELP_TEXT, parse_mode=ParseMode.HTML)

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self.guard(update):
            return
        running = sum(1 for j in self.jobs.values() if j.state == "running")
        queued = sum(1 for j in self.jobs.values() if j.state == "queued")
        uptime = int(time.time() - self.started_at)
        text = (
            f"📊 <b>Status</b>\n"
            f"Running downloads: {running}\n"
            f"Queued downloads: {queued}\n"
            f"Parallel download limit: {self.config.max_concurrent_downloads}\n"
            f"Maximum file size: {self.config.max_file_size_mb} MB\n"
            f"Temporary storage used: {human_size(self.storage.usage_bytes())} / {self.config.max_storage_mb} MB\n"
            f"Free disk space: {human_size(free_disk_bytes(self.config.download_dir))}\n"
            f"Uptime: {format_duration(uptime)}\n"
            f"yt-dlp version: {downloader.yt_dlp.version.__version__}"
        )
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)

    async def cmd_cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self.guard(update):
            return
        user_id = update.effective_user.id
        count = 0
        for job in self.jobs.values():
            if job.user_id == user_id and not job.cancel_event.is_set():
                job.cancel_event.set()
                count += 1
        if count:
            await update.effective_message.reply_text(f"🛑 Cancelling {count} download(s)…")
        else:
            await update.effective_message.reply_text("You have no downloads to cancel.")

    # -------------------------------------------------------------- URL intake
    async def on_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self.guard(update):
            return
        message = update.effective_message
        user_id = update.effective_user.id

        allowed, wait = self.rate_limiter.check(user_id)
        if not allowed:
            await message.reply_text(f"⏳ You're sending requests too quickly. Please wait {wait} seconds.")
            return

        raw_url = extract_url(message.text or message.caption)
        if not raw_url:
            await message.reply_text("Please send a video link that starts with http:// or https://.")
            return
        try:
            url = await validate_url_async(raw_url, self.config.max_url_length)
        except URLValidationError as exc:
            await message.reply_text(f"❌ {exc}")
            return

        platform = detect_platform(url)
        status = await message.reply_text(f"🔎 Checking link ({platform})…")

        try:
            info = await asyncio.to_thread(
                downloader.extract_info,
                url,
                self.config.ytdlp_retries,
                self.config.socket_timeout,
                self.config.max_duration_minutes,
            )
        except DownloadProblem as exc:
            logger.info("Metadata failed for %s: %s", url, exc)
            await self.edit_status(context.bot, status.chat_id, status.message_id, f"❌ {html.escape(exc.user_message)}")
            return
        except Exception:
            logger.exception("Unexpected error while reading %s", url)
            await self.edit_status(context.bot, status.chat_id, status.message_id,
                                   "❌ Something went wrong while reading that link. Please try again.")
            return

        options = build_options(info, self.config.max_file_size_bytes)
        if not options:
            await self.edit_status(context.bot, status.chat_id, status.message_id,
                                   "❌ No downloadable video or audio was found at that link.")
            return

        title = str(info.get("title") or "Untitled video")
        duration = info.get("duration")
        extractor = str(info.get("extractor_key") or "")
        if platform == "Other website" and extractor and extractor.lower() != "generic":
            platform = extractor
        if platform == "Direct video link" and extractor and extractor.lower() != "generic":
            platform = extractor

        self.expire_pending()
        request_id = secrets.token_hex(4)
        self.pending[request_id] = PendingRequest(
            request_id=request_id,
            user_id=user_id,
            chat_id=message.chat_id,
            url=url,
            title=title,
            platform=platform,
            duration=duration,
            options={o.key: o for o in options},
        )

        caption = (
            f"🎬 <b>{html.escape(title[:300])}</b>\n\n"
            f"🌐 Platform: {html.escape(platform)}\n"
            f"⏱ Duration: {format_duration(duration)}\n"
            f"📦 Telegram limit: {self.config.max_file_size_mb} MB\n\n"
            "Choose a download option:"
        )
        keyboard = self.build_keyboard(request_id, options)

        thumb_dir = (self.config.download_dir / f"thumb_{request_id}").resolve()
        self.registry.register(f"thumb_{request_id}", thumb_dir)
        thumb = await asyncio.to_thread(downloader.fetch_thumbnail, info, thumb_dir)
        sent = False
        try:
            if thumb is not None:
                with thumb.open("rb") as fh:
                    await telegram_retry(
                        context.bot.send_photo, chat_id=message.chat_id, photo=fh, caption=caption,
                        parse_mode=ParseMode.HTML, reply_markup=keyboard,
                        reply_to_message_id=message.message_id,
                    )
                sent = True
            elif info.get("thumbnail") and str(info["thumbnail"]).startswith("https://"):
                await context.bot.send_photo(
                    chat_id=message.chat_id, photo=info["thumbnail"], caption=caption,
                    parse_mode=ParseMode.HTML, reply_markup=keyboard,
                )
                sent = True
        except TelegramError as exc:
            logger.info("Could not send thumbnail: %s", exc)
        finally:
            downloader.cleanup_dir(thumb_dir)
            self.registry.unregister(thumb_dir)

        if sent:
            try:
                await status.delete()
            except TelegramError:
                pass
        else:
            try:
                await telegram_retry(
                    context.bot.edit_message_text, chat_id=status.chat_id, message_id=status.message_id,
                    text=caption, parse_mode=ParseMode.HTML, reply_markup=keyboard,
                )
            except TelegramError:
                await message.reply_text(caption, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    @staticmethod
    def build_keyboard(request_id: str, options: list[DownloadOption]) -> InlineKeyboardMarkup:
        rows: list[list[InlineKeyboardButton]] = []
        video_buttons = [
            InlineKeyboardButton(o.label, callback_data=f"dl|{request_id}|{o.key}")
            for o in options if o.kind == "video"
        ]
        audio_buttons = [
            InlineKeyboardButton(o.label, callback_data=f"dl|{request_id}|{o.key}")
            for o in options if o.kind == "audio"
        ]
        for i in range(0, len(video_buttons), 2):
            rows.append(video_buttons[i:i + 2])
        if audio_buttons:
            rows.append(audio_buttons)
        rows.append([InlineKeyboardButton("✖️ Close", callback_data=f"close|{request_id}")])
        return InlineKeyboardMarkup(rows)

    # --------------------------------------------------------------- callbacks
    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not await self.guard(update):
            return
        data = query.data or ""
        parts = data.split("|")
        user_id = update.effective_user.id

        if parts[0] == "close" and len(parts) == 2:
            self.pending.pop(parts[1], None)
            await query.answer()
            try:
                await query.message.delete()
            except TelegramError:
                pass
            return

        if parts[0] != "dl" or len(parts) != 3:
            await query.answer()
            return

        _, request_id, option_key = parts
        self.expire_pending()
        request = self.pending.get(request_id)
        if request is None or request.user_id != user_id:
            await query.answer("This request has expired. Please send the link again.", show_alert=True)
            return
        option = request.options.get(option_key)
        if option is None:
            await query.answer("Unknown option.", show_alert=True)
            return

        if self.user_job_count(user_id) >= self.config.max_pending_per_user:
            await query.answer(
                f"You already have {self.config.max_pending_per_user} downloads in progress. "
                "Please wait for them to finish.",
                show_alert=True,
            )
            return

        decision = self.storage.check_before_download(
            option.estimated_size, fallback_bytes=self.config.max_file_size_bytes
        )
        if not decision.allowed:
            # Keep the request so the user can pick another option or retry later.
            await query.answer(decision.reason[:200], show_alert=True)
            return

        await query.answer("Starting download…")
        self.pending.pop(request_id, None)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except TelegramError:
            pass

        chat_id = query.message.chat_id if query.message else request.chat_id
        queued = self.semaphore.locked()
        status = await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"⏳ <b>{html.escape(request.title[:120])}</b>\n{html.escape(option.label)}\n\n"
                + ("Waiting in queue…" if queued else "Preparing download…")
            ),
            parse_mode=ParseMode.HTML,
        )

        job = Job(job_id=secrets.token_hex(4), user_id=user_id, title=request.title, option_label=option.label)
        self.jobs[job.job_id] = job
        task = asyncio.create_task(self.run_job(context.bot, job, request, option, chat_id, status.message_id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    # -------------------------------------------------------------------- jobs
    async def run_job(self, bot: Any, job: Job, request: PendingRequest, option: DownloadOption,
                      chat_id: int, status_id: int) -> None:
        job_dir = (self.config.download_dir / f"job_{job.job_id}").resolve()
        job.directory = job_dir
        self.registry.register(job.job_id, job_dir)
        reporter: ProgressReporter | None = None
        try:
            async with self.semaphore:
                if job.cancel_event.is_set():
                    raise Cancelled()
                # Re-check storage when the download actually starts (it may have waited in the queue).
                decision = self.storage.check_before_download(
                    option.estimated_size, fallback_bytes=self.config.max_file_size_bytes
                )
                if not decision.allowed:
                    await self.edit_status(
                        bot, chat_id, status_id,
                        f"❌ <b>{html.escape(request.title[:120])}</b>\n{html.escape(decision.reason)}",
                    )
                    return
                job.state = "running"
                job_dir.mkdir(parents=True, exist_ok=True)
                budget_state = {"budget": 0, "checked": 0.0}

                def storage_exceeded() -> bool:
                    now = time.monotonic()
                    if now - budget_state["checked"] > 10 or budget_state["budget"] == 0:
                        budget_state["budget"] = self.storage.job_budget_bytes(job_dir)
                        budget_state["checked"] = now
                    return directory_size(job_dir) > budget_state["budget"]
                reporter = ProgressReporter(
                    asyncio.get_running_loop(), bot, chat_id, status_id,
                    request.title, option.label, self.config.progress_update_interval,
                )
                await self.edit_status(
                    bot, chat_id, status_id,
                    f"⬇️ <b>{html.escape(request.title[:120])}</b>\n{html.escape(option.label)}\n\nStarting download…",
                )
                path = await asyncio.to_thread(
                    downloader.download,
                    request.url,
                    option.key,
                    job_dir,
                    retries=self.config.ytdlp_retries,
                    socket_timeout=self.config.socket_timeout,
                    progress_cb=reporter,
                    cancel_event=job.cancel_event,
                    max_bytes=self.config.max_file_size_bytes,
                    storage_check=storage_exceeded,
                    max_storage_mb=self.config.max_storage_mb,
                )
                reporter.close()
                if job.cancel_event.is_set():
                    raise Cancelled()

                size = path.stat().st_size
                if not fits_size_limit(size, self.config.max_file_size_bytes):
                    hint = (
                        " Please choose a lower quality or an audio option."
                        if option.kind == "video" else ""
                    )
                    await self.edit_status(
                        bot, chat_id, status_id,
                        f"❌ <b>{html.escape(request.title[:120])}</b>\n"
                        f"The {html.escape(option.label)} file is {human_size(size)}, which is larger than the "
                        f"{self.config.max_file_size_mb} MB limit for sending files through Telegram.{hint}",
                    )
                    return

                await self.edit_status(
                    bot, chat_id, status_id,
                    f"📤 <b>{html.escape(request.title[:120])}</b>\nUploading {human_size(size)} to Telegram…",
                )
                await bot.send_chat_action(
                    chat_id=chat_id,
                    action=ChatAction.UPLOAD_VIDEO if option.kind == "video" else ChatAction.UPLOAD_VOICE,
                )
                await self.send_file(bot, chat_id, path, request, option)
                await self.edit_status(
                    bot, chat_id, status_id,
                    f"✅ <b>{html.escape(request.title[:120])}</b>\n{html.escape(option.label)} delivered ({human_size(size)}).",
                )
        except Cancelled:
            await self.edit_status(bot, chat_id, status_id,
                                   f"🛑 <b>{html.escape(request.title[:120])}</b>\nDownload cancelled.")
        except DownloadProblem as exc:
            logger.info("Download failed for %s (%s): %s", request.url, option.key, exc)
            await self.edit_status(
                bot, chat_id, status_id,
                f"❌ <b>{html.escape(request.title[:120])}</b>\n{html.escape(exc.user_message)}",
            )
        except Forbidden:
            logger.warning("Cannot send to chat %s: bot was blocked", chat_id)
        except TelegramError as exc:
            logger.warning("Telegram error while delivering %s: %s", request.url, exc)
            message = "❌ Telegram could not receive the file."
            if "too large" in str(exc).lower() or "entity too large" in str(exc).lower():
                message = (
                    f"❌ The file is too large to send through Telegram "
                    f"(limit {self.config.max_file_size_mb} MB). Please choose a lower quality."
                )
            await self.edit_status(bot, chat_id, status_id, message)
        except Exception:
            logger.exception("Unexpected error in job %s", job.job_id)
            await self.edit_status(bot, chat_id, status_id,
                                   "❌ An unexpected error occurred. Please try again.")
        finally:
            if reporter is not None:
                reporter.close()
            # Runs after successful delivery and after every failure/cancellation.
            downloader.cleanup_dir(job_dir)
            self.registry.unregister(job_dir)
            self.jobs.pop(job.job_id, None)

    async def send_file(self, bot: Any, chat_id: int, path: Path, request: PendingRequest,
                        option: DownloadOption) -> None:
        media = await asyncio.to_thread(downloader.probe_media, path)
        duration = media.get("duration") or (int(request.duration) if request.duration else None)
        caption = f"{request.title[:900]}\n\n{option.label.replace('⚠️ large', '').strip()}"
        filename = safe_filename(request.title, path.suffix)

        thumb_path: Path | None = None
        try:
            if option.kind == "video":
                thumb_path = path.parent / "video_thumb.jpg"
                await asyncio.to_thread(self._make_video_thumbnail, path, thumb_path)
                if not thumb_path.exists():
                    thumb_path = None

            async def _send() -> Any:
                with path.open("rb") as fh:
                    media_file = InputFile(fh, filename=filename)
                    if option.kind == "video":
                        thumb_fh = thumb_path.open("rb") if thumb_path else None
                        try:
                            return await bot.send_video(
                                chat_id=chat_id,
                                video=media_file,
                                caption=caption,
                                duration=duration,
                                width=media.get("width"),
                                height=media.get("height"),
                                thumbnail=thumb_fh,
                                supports_streaming=True,
                            )
                        finally:
                            if thumb_fh:
                                thumb_fh.close()
                    return await bot.send_audio(
                        chat_id=chat_id,
                        audio=media_file,
                        caption=caption,
                        duration=duration,
                        title=request.title[:64],
                    )

            try:
                await telegram_retry(_send, attempts=3)
            except BadRequest as exc:
                logger.info("Sending as media failed (%s); sending as document instead.", exc)
                with path.open("rb") as fh:
                    await telegram_retry(
                        bot.send_document, chat_id=chat_id, document=InputFile(fh, filename=filename),
                        caption=caption,
                    )
        finally:
            if thumb_path is not None:
                thumb_path.unlink(missing_ok=True)

    @staticmethod
    def _make_video_thumbnail(video: Path, out: Path) -> None:
        import subprocess

        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-ss", "1", "-i", str(video), "-vf",
                    "scale=320:320:force_original_aspect_ratio=decrease", "-frames:v", "1", str(out),
                ],
                capture_output=True, timeout=60, check=False,
            )
        except Exception:
            pass

    async def on_unsupported(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self.guard(update):
            return
        await update.effective_message.reply_text("Please send a video link as text.")

    # ------------------------------------------------------------- maintenance
    async def periodic_cleanup(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        self.expire_pending()
        await asyncio.to_thread(self.storage.run_maintenance)

    async def on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        logger.error("Unhandled error: %s", context.error, exc_info=context.error)


async def post_init(application: Application) -> None:
    await application.bot.set_my_commands([
        BotCommand("start", "Welcome message"),
        BotCommand("help", "How to use the bot"),
        BotCommand("cancel", "Cancel your downloads"),
        BotCommand("status", "Show bot status"),
    ])
    me = await application.bot.get_me()
    logger.info("Bot started as @%s", me.username)


def build_application(config: Config) -> Application:
    videobot = VideoBot(config)
    config.download_dir.mkdir(parents=True, exist_ok=True)

    builder = (
        ApplicationBuilder()
        .token(config.bot_token)
        .concurrent_updates(True)
        .rate_limiter(AIORateLimiter())
        .connect_timeout(30)
        .read_timeout(60)
        .write_timeout(60)
        .media_write_timeout(600)
        .pool_timeout(30)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
    )
    if config.uses_local_api:
        base = config.api_base_url.rstrip("/")
        builder = builder.base_url(f"{base}/bot").base_file_url(f"{base}/file/bot")
        if config.local_mode:
            builder = builder.local_mode(True)
    application = builder.build()
    application.bot_data["videobot"] = videobot

    application.add_handler(CommandHandler("start", videobot.cmd_start))
    application.add_handler(CommandHandler("help", videobot.cmd_help))
    application.add_handler(CommandHandler("status", videobot.cmd_status))
    application.add_handler(CommandHandler("cancel", videobot.cmd_cancel))
    application.add_handler(CallbackQueryHandler(videobot.on_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, videobot.on_message))
    application.add_handler(MessageHandler(~filters.COMMAND & ~filters.StatusUpdate.ALL, videobot.on_unsupported))
    application.add_error_handler(videobot.on_error)

    if application.job_queue is not None:
        interval = config.cleanup_interval_minutes * 60
        application.job_queue.run_repeating(videobot.periodic_cleanup, interval=interval, first=interval)
    return application


async def post_shutdown(application: Application) -> None:
    videobot: VideoBot = application.bot_data["videobot"]
    for job in videobot.jobs.values():
        job.cancel_event.set()
    removed = videobot.storage.cleanup_all_inactive()
    logger.info("Shutdown cleanup removed %d temporary item(s).", removed)


def install_health_endpoint() -> None:
    """Add GET /health (and GET /) to python-telegram-bot's tornado webhook server.

    PTB builds its webhook tornado application internally, so the health routes are
    added by wrapping ``WebhookAppClass.__init__``. Render uses /health to check the service.
    """
    import tornado.web
    from telegram.ext._utils import webhookhandler

    if getattr(webhookhandler.WebhookAppClass, "_health_installed", False):
        return

    class HealthHandler(tornado.web.RequestHandler):
        def get(self) -> None:
            self.set_header("Content-Type", "text/plain; charset=utf-8")
            self.write("ok")

        def head(self) -> None:
            self.set_status(200)

    original_init = webhookhandler.WebhookAppClass.__init__

    def patched_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self.add_handlers(r".*$", [(r"/health/?", HealthHandler), (r"/", HealthHandler)])

    webhookhandler.WebhookAppClass.__init__ = patched_init
    webhookhandler.WebhookAppClass._health_installed = True


def run_webhook_mode(application: Application, config: Config) -> None:
    install_health_endpoint()
    full_url = f"{config.webhook_url}/{config.webhook_path}"
    logger.info(
        "Starting in webhook mode on 0.0.0.0:%d (health check: /health). Public URL host: %s",
        config.port, config.webhook_url,
    )
    application.run_webhook(
        listen="0.0.0.0",
        port=config.port,
        url_path=config.webhook_path,
        webhook_url=full_url,
        secret_token=config.webhook_secret,
        allowed_updates=Update.ALL_TYPES,
        # Keep updates that arrived while a sleeping free instance was waking up.
        drop_pending_updates=False,
    )


def main() -> None:
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        sys.exit(2)

    logging.basicConfig(
        level=getattr(logging, config.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if not downloader.ffmpeg_available():
        print("Configuration error: FFmpeg (ffmpeg and ffprobe) is not installed or not on PATH.", file=sys.stderr)
        sys.exit(2)

    logger.info(
        "Starting bot. Allowed users: %d. Max file size: %d MB. Parallel downloads: %d.",
        len(config.allowed_user_ids), config.max_file_size_mb, config.max_concurrent_downloads,
    )
    # Startup cleanup: remove anything left over from a previous run or crash.
    config.download_dir.mkdir(parents=True, exist_ok=True)
    startup_storage = StorageManager(
        config.download_dir.resolve(),
        config.max_storage_mb * 1024 * 1024,
        config.min_free_disk_mb * 1024 * 1024,
        config.stale_file_minutes * 60,
    )
    startup_storage.cleanup_all_inactive()

    application = build_application(config)
    try:
        if config.use_webhook:
            run_webhook_mode(application, config)
        else:
            logger.info("Starting in polling mode.")
            application.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)
    except InvalidToken:
        print(
            "Telegram rejected BOT_TOKEN. Copy the token again from @BotFather and update your .env file.",
            file=sys.stderr,
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
