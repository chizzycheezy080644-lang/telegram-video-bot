import hashlib

import pytest

from config import ConfigError, load_config

TOKEN = "123456789:AAFakeTokenForTestingPurposesOnly123"

VARS = [
    "BOT_TOKEN", "ALLOWED_USER_IDS", "WEBHOOK_URL", "RENDER_EXTERNAL_URL", "RENDER", "WEBHOOK_SECRET",
    "PORT", "DOWNLOAD_DIR", "MAX_STORAGE_MB", "MIN_FREE_DISK_MB", "TELEGRAM_API_BASE_URL",
    "TELEGRAM_LOCAL_MODE",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for v in VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    monkeypatch.setenv("ALLOWED_USER_IDS", "42")


def test_polling_by_default():
    cfg = load_config(None)
    assert not cfg.use_webhook
    assert str(cfg.download_dir) == "downloads"
    assert cfg.max_storage_mb == 1024


def test_webhook_url_enables_webhook(monkeypatch):
    monkeypatch.setenv("WEBHOOK_URL", "https://example.onrender.com/")
    cfg = load_config(None)
    assert cfg.use_webhook
    assert cfg.webhook_url == "https://example.onrender.com"
    assert cfg.webhook_path.startswith("telegram/")
    assert cfg.port == 10000


def test_render_external_url_enables_webhook_and_render_defaults(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://my-bot.onrender.com")
    monkeypatch.setenv("PORT", "10000")
    cfg = load_config(None)
    assert cfg.use_webhook and cfg.on_render
    assert cfg.webhook_url == "https://my-bot.onrender.com"
    assert str(cfg.download_dir) == "/tmp/telegram-video-bot"
    assert cfg.max_storage_mb == 400
    assert cfg.min_free_disk_mb == 100
    assert cfg.max_concurrent_downloads == 2


def test_webhook_url_takes_priority(monkeypatch):
    monkeypatch.setenv("WEBHOOK_URL", "https://custom.example.com")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://my-bot.onrender.com")
    assert load_config(None).webhook_url == "https://custom.example.com"


def test_default_secret_is_derived_from_token_and_stable():
    cfg = load_config(None)
    expected = hashlib.sha256(f"webhook-secret:{TOKEN}".encode()).hexdigest()
    assert cfg.webhook_secret == expected
    assert TOKEN not in cfg.webhook_secret
    assert load_config(None).webhook_path == cfg.webhook_path


def test_custom_secret_changes_path(monkeypatch):
    default_path = load_config(None).webhook_path
    monkeypatch.setenv("WEBHOOK_SECRET", "My_Secret-123")
    cfg = load_config(None)
    assert cfg.webhook_secret == "My_Secret-123"
    assert cfg.webhook_path != default_path


def test_invalid_secret_rejected(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", "bad secret!")
    with pytest.raises(ConfigError):
        load_config(None)


def test_invalid_webhook_url_rejected(monkeypatch):
    monkeypatch.setenv("WEBHOOK_URL", "my-bot.onrender.com")
    with pytest.raises(ConfigError):
        load_config(None)


def test_explicit_storage_overrides_render_default(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("MAX_STORAGE_MB", "300")
    monkeypatch.setenv("DOWNLOAD_DIR", "/tmp/custom")
    cfg = load_config(None)
    assert cfg.max_storage_mb == 300
    assert str(cfg.download_dir) == "/tmp/custom"
