"""yt-dlp wrapper: metadata extraction, downloading, FFmpeg conversion and thumbnails.

All functions here are blocking and are meant to be run in a worker thread.
No cookies, logins or credentials are ever used: only publicly accessible
content can be downloaded.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import shutil
import time
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

import httpx
import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError

from formats import audio_format_selector, video_format_selector
from security import URLValidationError, check_host_is_public, validate_url_syntax

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], None]


class DownloadProblem(Exception):
    """A download failed; ``user_message`` is safe and clear to show in chat."""

    def __init__(self, user_message: str, detail: str = "") -> None:
        super().__init__(detail or user_message)
        self.user_message = user_message


class Cancelled(DownloadProblem):
    def __init__(self) -> None:
        super().__init__("Download cancelled.")


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def js_runtime_options() -> dict[str, Any]:
    """Enable an installed JavaScript runtime (needed for full YouTube support)."""
    runtimes: dict[str, dict[str, Any]] = {}
    if shutil.which("deno"):
        runtimes["deno"] = {}
    if shutil.which("node"):
        runtimes["node"] = {}
    return {"js_runtimes": runtimes} if runtimes else {}


class _YDLLogger:
    def debug(self, msg: str) -> None:
        if not msg.startswith("[debug] "):
            logger.debug("yt-dlp: %s", msg)

    def info(self, msg: str) -> None:
        logger.debug("yt-dlp: %s", msg)

    def warning(self, msg: str) -> None:
        logger.debug("yt-dlp warning: %s", msg)

    def error(self, msg: str) -> None:
        logger.info("yt-dlp error: %s", msg)


def base_ydl_options(retries: int = 5, socket_timeout: int = 30) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _YDLLogger(),
        "noplaylist": True,
        "retries": retries,
        "fragment_retries": retries,
        "extractor_retries": max(retries // 2, 1),
        "file_access_retries": 3,
        "socket_timeout": socket_timeout,
        "concurrent_fragment_downloads": 2,
        "cachedir": False,
        "overwrites": True,
        "nopart": False,
        # Never use cookies or credentials: no bypassing logins or access restrictions.
        "cookiefile": None,
        "usenetrc": False,
        "geo_bypass": False,
    }
    opts.update(js_runtime_options())
    return opts


_ERROR_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"drm|protected by", re.I),
     "This video is DRM-protected. DRM-protected content cannot be downloaded."),
    (re.compile(r"private video|this video is private|is private", re.I),
     "This video is private. Only publicly accessible videos can be downloaded."),
    (re.compile(r"unable to obtain file audio codec|does not contain any stream|no audio", re.I),
     "This video has no audio track, so audio cannot be extracted. Please choose a video option instead."),
    (re.compile(r"logged-in|log in required|login required", re.I),
     "The website refused anonymous access to this video (it may require signing in, or it may be "
     "blocking the server). Only publicly accessible videos can be downloaded."),
    (re.compile(r"sign in|log ?in|authentication|members[- ]only|premium|purchase|paid|subscription",
                re.I),
     "This video requires signing in, a membership or a purchase. "
     "Only publicly accessible videos can be downloaded."),
    (re.compile(r"http error 403|forbidden|impersonat", re.I),
     "The website refused the request (HTTP 403). It may be blocking downloads from this server. "
     "Please try again later or try another link."),
    (re.compile(r"age[- ]restricted|confirm your age|inappropriate for some users", re.I),
     "This video is age-restricted and requires a signed-in account, so it cannot be downloaded."),
    (re.compile(r"not available in your country|geo|blocked in your", re.I),
     "This video is not available in the server's country."),
    (re.compile(r"video unavailable|has been removed|no longer available|does not exist|not found|404", re.I),
     "This video is unavailable or has been removed."),
    (re.compile(r"unsupported url|no video|unable to extract|no suitable", re.I),
     "I couldn't find a downloadable video at that link. Please check the link."),
    (re.compile(r"live event|is live|live stream", re.I),
     "Live streams cannot be downloaded. Please wait until the stream has finished."),
    (re.compile(r"requested format (is )?not available", re.I),
     "The selected quality is not available for this video. Please try another option."),
    (re.compile(r"ffmpeg|ffprobe", re.I),
     "FFmpeg is missing or failed on the server. Please check the installation."),
    (re.compile(r"timed? ?out|temporary failure|connection|network|unable to download|http error 5\d\d|429",
                re.I),
     "A network problem occurred while contacting the website. Please try again in a minute."),
    (re.compile(r"cancelled", re.I), "Download cancelled."),
]


def friendly_error(exc: BaseException) -> str:
    text = str(exc)
    for pattern, message in _ERROR_PATTERNS:
        if pattern.search(text):
            return message
    return "The download failed. The website may have changed or blocked the request. Please try again later."


def _check_redirects(url: str, max_redirects: int = 5, timeout: float = 15.0) -> None:
    """Follow redirects manually and make sure every hop points to a public host.

    Network errors here are ignored: yt-dlp will report real problems itself.
    """
    current = url
    headers = {"User-Agent": "Mozilla/5.0 (compatible; TelegramVideoBot/1.0)", "Range": "bytes=0-0"}
    try:
        with httpx.Client(follow_redirects=False, timeout=timeout, headers=headers) as client:
            for _ in range(max_redirects + 1):
                try:
                    validate_url_syntax(current)
                    check_host_is_public(urlsplit(current).hostname or "")
                except URLValidationError as exc:
                    raise DownloadProblem(
                        "That link redirects to an address that is not allowed.", str(exc)
                    ) from exc
                try:
                    with client.stream("GET", current) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("location")
                            if not location:
                                return
                            current = urljoin(current, location)
                            continue
                        return
                except httpx.HTTPError:
                    return
            raise DownloadProblem("That link redirects too many times.")
    except DownloadProblem:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Redirect check skipped: %s", exc)


def _single_video(info: dict[str, Any]) -> dict[str, Any]:
    """If a playlist/carousel was returned, use its first video entry."""
    if info.get("_type") in ("playlist", "multi_video"):
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise DownloadProblem("I couldn't find a video at that link.")
        info = entries[0]
        if info.get("_type") in ("playlist", "multi_video"):
            return _single_video(info)
    return info


def _check_downloadable(info: dict[str, Any], max_duration_minutes: int = 0) -> None:
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise DownloadProblem("Live streams cannot be downloaded. Please wait until the stream has finished.")
    if info.get("_type") == "playlist":
        raise DownloadProblem("I couldn't find a video at that link.")
    formats = info.get("formats")
    if formats:
        if all(f.get("has_drm") for f in formats):
            raise DownloadProblem("This video is DRM-protected. DRM-protected content cannot be downloaded.")
    elif info.get("has_drm"):
        raise DownloadProblem("This video is DRM-protected. DRM-protected content cannot be downloaded.")
    if not formats and not info.get("url"):
        raise DownloadProblem("I couldn't find a downloadable video at that link.")
    duration = info.get("duration")
    if max_duration_minutes and duration and duration > max_duration_minutes * 60:
        raise DownloadProblem(
            f"This video is longer than the configured limit of {max_duration_minutes} minutes."
        )


def extract_info(
    url: str,
    retries: int = 5,
    socket_timeout: int = 30,
    max_duration_minutes: int = 0,
) -> dict[str, Any]:
    """Fetch metadata without downloading. Returns a sanitized info dict."""
    _check_redirects(url)
    opts = base_ydl_options(retries, socket_timeout)
    opts["skip_download"] = True
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info is None:
                raise DownloadProblem("I couldn't find a video at that link.")
            info = _single_video(info)
            info = ydl.sanitize_info(info)
    except DownloadProblem:
        raise
    except DownloadError as exc:
        raise DownloadProblem(friendly_error(exc), str(exc)) from exc
    except Exception as exc:
        raise DownloadProblem(friendly_error(exc), str(exc)) from exc
    _check_downloadable(info, max_duration_minutes)
    return info


class _AbortState:
    """Shared flag set by hooks when a download must stop for a size/storage reason."""

    def __init__(self) -> None:
        self.reason: str | None = None  # "too_large" or "storage"


def _make_hooks(
    progress_cb: ProgressCallback | None,
    cancel_event: threading.Event | None,
    max_bytes: int | None,
    abort_state: _AbortState,
    storage_check: Callable[[], bool] | None = None,
    job_dir: Path | None = None,
) -> tuple[Callable[[dict[str, Any]], None], Callable[[dict[str, Any]], None]]:
    last_storage_check = [-100.0]

    def check_limits(d: dict[str, Any] | None) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Cancelled by user")
        if max_bytes and d is not None:
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            downloaded = d.get("downloaded_bytes") or 0
            # A single stream larger than the Telegram limit can never produce a sendable file.
            if (total and total > max_bytes) or downloaded > max_bytes:
                abort_state.reason = "too_large"
                raise DownloadCancelled("File too large")
        if storage_check is not None:
            now = time.monotonic()
            if now - last_storage_check[0] >= 1.0:
                last_storage_check[0] = now
                if storage_check():
                    abort_state.reason = "storage"
                    raise DownloadCancelled("Storage limit reached")
        if max_bytes and job_dir is not None and d is None:
            # During conversion the folder can hold the source plus the converted file.
            if _dir_size(job_dir) > max_bytes * 2 + 10 * 1024 * 1024:
                abort_state.reason = "too_large"
                raise DownloadCancelled("File too large")

    def progress_hook(d: dict[str, Any]) -> None:
        check_limits(d)
        if progress_cb is not None:
            progress_cb(d)

    def postprocessor_hook(d: dict[str, Any]) -> None:
        check_limits(None)
        if progress_cb is not None:
            progress_cb({"status": "processing", "postprocessor": d.get("postprocessor")})

    return progress_hook, postprocessor_hook


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for child in path.rglob("*"):
            try:
                if child.is_file():
                    total += child.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return total


def _final_file(job_dir: Path, kind: str) -> Path | None:
    exts = {".mp4"} if kind == "video" else {".mp3", ".m4a"}
    candidates = [
        p for p in job_dir.iterdir()
        if p.is_file() and p.suffix.lower() in exts and not p.name.endswith(".part")
    ]
    if not candidates and kind == "video":
        candidates = [
            p for p in job_dir.iterdir()
            if p.is_file() and p.suffix.lower() in {".mkv", ".webm", ".mov"}
        ]
    if not candidates:
        candidates = [
            p for p in job_dir.iterdir()
            if p.is_file() and p.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".part", ".ytdl", ".json"}
        ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_size)


def probe_media(path: Path) -> dict[str, Any]:
    """Return duration/width/height and codecs using ffprobe."""
    result: dict[str, Any] = {}
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration:stream=codec_type,codec_name,width,height",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=60, check=False,
        )
        import json

        data = json.loads(out.stdout or "{}")
        duration = data.get("format", {}).get("duration")
        if duration:
            result["duration"] = int(float(duration))
        for stream in data.get("streams", []):
            if stream.get("codec_type") == "video" and "vcodec" not in result:
                result["vcodec"] = stream.get("codec_name")
                result["width"] = stream.get("width")
                result["height"] = stream.get("height")
            elif stream.get("codec_type") == "audio" and "acodec" not in result:
                result["acodec"] = stream.get("codec_name")
    except Exception as exc:
        logger.debug("ffprobe failed for %s: %s", path, exc)
    return result


def ensure_mp4(path: Path) -> Path:
    """Make sure a video file is an MP4 (remux if possible, otherwise re-encode)."""
    if path.suffix.lower() == ".mp4":
        return path
    target = path.with_suffix(".mp4")
    remux = subprocess.run(
        ["ffmpeg", "-y", "-i", str(path), "-c", "copy", "-movflags", "+faststart", str(target)],
        capture_output=True, timeout=1800, check=False,
    )
    if remux.returncode == 0 and target.exists() and target.stat().st_size > 0:
        path.unlink(missing_ok=True)
        return target
    encode = subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(path), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(target),
        ],
        capture_output=True, timeout=7200, check=False,
    )
    if encode.returncode == 0 and target.exists() and target.stat().st_size > 0:
        path.unlink(missing_ok=True)
        return target
    raise DownloadProblem("Converting the video to MP4 failed.")


def download(
    url: str,
    option_key: str,
    job_dir: Path,
    *,
    retries: int = 5,
    socket_timeout: int = 30,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    max_bytes: int | None = None,
    storage_check: Callable[[], bool] | None = None,
    max_storage_mb: int | None = None,
) -> Path:
    """Download the chosen option into ``job_dir`` and return the final file path."""
    job_dir.mkdir(parents=True, exist_ok=True)
    _check_redirects(url)
    opts = base_ydl_options(retries, socket_timeout)
    abort_state = _AbortState()
    progress_hook, postprocessor_hook = _make_hooks(
        progress_cb, cancel_event, max_bytes, abort_state, storage_check, job_dir
    )
    opts.update({
        "outtmpl": str(job_dir / "%(id).80s.%(ext)s"),
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "restrictfilenames": True,
    })

    if option_key in ("mp3", "m4a"):
        kind = "audio"
        opts["format"] = audio_format_selector()
        opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": option_key,
            "preferredquality": "192",
        }]
    else:
        kind = "video"
        target = int(option_key) if option_key.isdigit() else None
        opts["format"] = video_format_selector(target)
        opts["merge_output_format"] = "mp4"
        opts["postprocessors"] = [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Exception as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled() from exc
        if abort_state.reason == "too_large":
            limit = f" ({max_bytes // (1024 * 1024)} MB)" if max_bytes else ""
            raise DownloadProblem(
                f"This file is larger than the Telegram limit{limit}, so the download was stopped. "
                "Please choose a lower quality or an audio option.",
                str(exc),
            ) from exc
        if abort_state.reason == "storage":
            cap = f" of {max_storage_mb} MB" if max_storage_mb else ""
            raise DownloadProblem(
                f"The download was stopped because the bot's temporary storage limit{cap} "
                "or the server's free disk space was reached. Please try again later or choose a lower quality.",
                str(exc),
            ) from exc
        if isinstance(exc, (DownloadCancelled, DownloadError, Exception)):
            raise DownloadProblem(friendly_error(exc), str(exc)) from exc
        raise

    remove_leftovers(job_dir)
    final = _final_file(job_dir, kind)
    if final is None:
        raise DownloadProblem("The download finished but no file was produced.")
    if max_bytes and final.stat().st_size > max_bytes and kind == "audio":
        raise DownloadProblem(
            f"The audio file is larger than the Telegram limit ({max_bytes // (1024 * 1024)} MB)."
        )
    if kind == "video":
        final = ensure_mp4(final)
        remove_leftovers(job_dir, keep=final)
    elif final.suffix.lower() != f".{option_key}":
        probe = probe_media(final)
        if "acodec" not in probe:
            raise DownloadProblem(
                "This video has no audio track, so audio cannot be extracted. Please choose a video option instead."
            )
        raise DownloadProblem("Converting the audio failed.")
    return final


def fetch_thumbnail(info: dict[str, Any], job_dir: Path) -> Path | None:
    """Download the thumbnail and convert it to a Telegram-compatible JPEG."""
    url = info.get("thumbnail")
    if not url and info.get("thumbnails"):
        thumbs = [t for t in info["thumbnails"] if t.get("url")]
        url = thumbs[-1]["url"] if thumbs else None
    if not url or not isinstance(url, str):
        return None
    try:
        validate_url_syntax(url)
        host = urlsplit(url).hostname or ""
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            pass
        check_host_is_public(host)
    except URLValidationError:
        return None

    job_dir.mkdir(parents=True, exist_ok=True)
    raw = job_dir / "thumb_original"
    out = job_dir / "thumb.jpg"
    try:
        with httpx.Client(follow_redirects=False, timeout=15) as client:
            current = url
            for _ in range(5):
                with client.stream("GET", current) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            return None
                        current = urljoin(current, location)
                        validate_url_syntax(current)
                        check_host_is_public(urlsplit(current).hostname or "")
                        continue
                    if response.status_code >= 400:
                        return None
                    size = 0
                    with raw.open("wb") as fh:
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > 15 * 1024 * 1024:
                                return None
                            fh.write(chunk)
                    break
            else:
                return None
        # Telegram thumbnails: JPEG, max 320x320, max 200 KB.
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(raw), "-vf",
                "scale=320:320:force_original_aspect_ratio=decrease", "-frames:v", "1", str(out),
            ],
            capture_output=True, timeout=60, check=False,
        )
        if out.exists() and 0 < out.stat().st_size <= 200 * 1024:
            return out
    except Exception as exc:
        logger.debug("Thumbnail fetch failed: %s", exc)
    finally:
        raw.unlink(missing_ok=True)
    return None


_LEFTOVER_SUFFIXES = (".part", ".ytdl", ".temp", ".tmp")


def remove_leftovers(job_dir: Path, keep: Path | None = None) -> int:
    """Delete incomplete downloads (.part, .ytdl, fragments) and intermediate files in a job folder."""
    removed = 0
    if not job_dir.exists():
        return 0
    for child in job_dir.rglob("*"):
        if not child.is_file() or (keep is not None and child.resolve() == keep.resolve()):
            continue
        name = child.name.lower()
        is_fragment = ".part-frag" in name or name.endswith(_LEFTOVER_SUFFIXES) or name.endswith(".part")
        is_intermediate = keep is not None and child.suffix.lower() in {
            ".mkv", ".webm", ".mov", ".m4a", ".mp4", ".ts"
        } and not name.startswith("thumb")
        if is_fragment or is_intermediate:
            try:
                child.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def cleanup_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def cleanup_stale(download_dir: Path, max_age_seconds: float, active: set[Path] | None = None) -> int:
    """Delete job folders older than ``max_age_seconds``. Returns the number removed."""
    import time

    if not download_dir.exists():
        return 0
    active = active or set()
    removed = 0
    now = time.time()
    for child in download_dir.iterdir():
        if child.resolve() in active:
            continue
        try:
            age = now - child.stat().st_mtime
            if age < max_age_seconds:
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
            removed += 1
        except OSError:
            continue
    return removed
