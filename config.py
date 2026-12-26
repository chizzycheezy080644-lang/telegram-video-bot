"""Configuration loaded from environment variables (and an optional .env file)."""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

TOKEN_RE = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
OFFICIAL_API = "https://api.telegram.org"


class ConfigError(Exception):
    """Raised when the configuration is missing or invalid."""


def _get_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}.") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}, got {value}.")
    return value


def _get_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}.") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}, got {value}.")
    return value


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}.")


def parse_user_ids(raw: str) -> frozenset[int]:
    """Parse a comma/space separated list of Telegram user IDs."""
    ids: set[int] = set()
    for part in re.split(r"[,;\s]+", raw.strip()):
        if not part:
            continue
        if not re.fullmatch(r"\d{1,20}", part):
            raise ConfigError(
                f"ALLOWED_USER_IDS contains {part!r}, which is not a numeric Telegram user ID. "
                "Use numbers only, separated by commas, e.g. 123456789,987654321"
            )
        ids.add(int(part))
    return frozenset(ids)


@dataclass(frozen=True)
class Config:
    bot_token: str
    allowed_user_ids: frozenset[int]
    api_base_url: str = OFFICIAL_API
    local_mode: bool = False
    max_file_size_mb: int = 49
    max_concurrent_downloads: int = 2
    max_pending_per_user: int = 3
    rate_limit_requests: int = 6
    rate_limit_window_seconds: int = 60
    max_url_length: int = 2048
    progress_update_interval: float = 3.0
    download_dir: Path = field(default_factory=lambda: Path("downloads"))
    stale_file_minutes: int = 30
    cleanup_interval_minutes: int = 5
    max_storage_mb: int = 1024
    min_free_disk_mb: int = 200
    request_expiry_minutes: int = 30
    ytdlp_retries: int = 5
    socket_timeout: int = 30
    max_duration_minutes: int = 60  # 0 = no limit
    log_level: str = "INFO"
    webhook_url: str = ""  # empty = polling mode
    webhook_secret: str = ""
    webhook_path: str = ""
    port: int = 10000
    on_render: bool = False

    @property
    def use_webhook(self) -> bool:
        return bool(self.webhook_url)

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def uses_local_api(self) -> bool:
        return self.api_base_url.rstrip("/") != OFFICIAL_API


def load_config(env_file: str | os.PathLike[str] | None = ".env") -> Config:
    """Load and validate configuration. Raises ConfigError with a clear message."""
    if env_file is not None:
        load_dotenv(env_file, override=False)

    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise ConfigError("BOT_TOKEN is not set. Put the token from @BotFather in your .env file.")
    if not TOKEN_RE.match(token):
        raise ConfigError(
            "BOT_TOKEN does not look like a Telegram bot token. It should look like "
            "123456789:AAExampleTokenFromBotFather. Copy it again from @BotFather."
        )

    allowed = parse_user_ids(os.getenv("ALLOWED_USER_IDS", ""))
    if not allowed:
        raise ConfigError(
            "ALLOWED_USER_IDS is not set. Add your numeric Telegram user ID "
            "(get it from @userinfobot) so only you can use the bot."
        )

    api_base_url = os.getenv("TELEGRAM_API_BASE_URL", "").strip().rstrip("/") or OFFICIAL_API
    if not re.match(r"^https?://[^/\s]+", api_base_url):
        raise ConfigError("TELEGRAM_API_BASE_URL must start with http:// or https://.")
    local_mode = _get_bool("TELEGRAM_LOCAL_MODE", False)
    if local_mode and api_base_url == OFFICIAL_API:
        raise ConfigError(
            "TELEGRAM_LOCAL_MODE=true requires TELEGRAM_API_BASE_URL to point to your own "
            "local Bot API server, e.g. http://telegram-bot-api:8081"
        )

    default_max_mb = 1990 if local_mode else 49
    max_allowed_mb = 2000 if local_mode else 50
    max_file_size_mb = _get_int("MAX_FILE_SIZE_MB", default_max_mb, 1, max_allowed_mb)

    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ConfigError("LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL.")

    on_render = os.getenv("RENDER", "").strip().lower() == "true" or bool(
        os.getenv("RENDER_EXTERNAL_URL", "").strip()
    )
    # On Render the disk is ephemeral; keep temporary files under /tmp by default.
    default_download_dir = "/tmp/telegram-video-bot" if on_render else "downloads"
    download_dir = Path(os.getenv("DOWNLOAD_DIR", "").strip() or default_download_dir).expanduser()

    webhook_url = os.getenv("WEBHOOK_URL", "").strip() or os.getenv("RENDER_EXTERNAL_URL", "").strip()
    webhook_url = webhook_url.rstrip("/")
    if webhook_url and not re.match(r"^https?://[^/\s]+", webhook_url):
        raise ConfigError("WEBHOOK_URL must start with https:// (or http:// for local tests).")

    webhook_secret = os.getenv("WEBHOOK_SECRET", "").strip()
    if not webhook_secret:
        # Stable default derived from the bot token (never reveals the token itself).
        webhook_secret = hashlib.sha256(f"webhook-secret:{token}".encode()).hexdigest()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", webhook_secret):
        raise ConfigError(
            "WEBHOOK_SECRET may only contain letters, numbers, underscores and hyphens (1-256 characters)."
        )
    # Secret URL path: derived from the secret so the path itself is hard to guess.
    webhook_path = "telegram/" + hashlib.sha256(f"webhook-path:{webhook_secret}".encode()).hexdigest()[:32]
    port = _get_int("PORT", 10000, 1, 65535)

    default_storage_mb = 400 if on_render else 1024
    default_free_disk_mb = 100 if on_render else 200

    return Config(
        bot_token=token,
        allowed_user_ids=allowed,
        api_base_url=api_base_url,
        local_mode=local_mode,
        max_file_size_mb=max_file_size_mb,
        max_concurrent_downloads=_get_int("MAX_CONCURRENT_DOWNLOADS", 2, 1, 10),
        max_pending_per_user=_get_int("MAX_PENDING_PER_USER", 3, 1, 20),
        rate_limit_requests=_get_int("RATE_LIMIT_REQUESTS", 6, 1, 100),
        rate_limit_window_seconds=_get_int("RATE_LIMIT_WINDOW_SECONDS", 60, 5, 3600),
        max_url_length=_get_int("MAX_URL_LENGTH", 2048, 50, 8192),
        progress_update_interval=_get_float("PROGRESS_UPDATE_INTERVAL", 3.0, 1.0, 60.0),
        download_dir=download_dir,
        stale_file_minutes=_get_int(
            "STALE_FILE_MINUTES" if os.getenv("STALE_FILE_MINUTES", "").strip() else "TEMP_FILE_MAX_AGE_MINUTES",
            30, 1, 10080,
        ),
        cleanup_interval_minutes=_get_int("CLEANUP_INTERVAL_MINUTES", 5, 1, 1440),
        max_storage_mb=_get_int("MAX_STORAGE_MB", default_storage_mb, 50, 1_000_000),
        min_free_disk_mb=_get_int("MIN_FREE_DISK_MB", default_free_disk_mb, 0, 1_000_000),
        request_expiry_minutes=_get_int("REQUEST_EXPIRY_MINUTES", 30, 1, 1440),
        ytdlp_retries=_get_int("YTDLP_RETRIES", 5, 0, 20),
        socket_timeout=_get_int("SOCKET_TIMEOUT", 30, 5, 300),
        max_duration_minutes=_get_int("MAX_DURATION_MINUTES", 60, 0, 100000),
        log_level=log_level,
        webhook_url=webhook_url,
        webhook_secret=webhook_secret,
        webhook_path=webhook_path,
        port=port,
        on_render=on_render,
    )
