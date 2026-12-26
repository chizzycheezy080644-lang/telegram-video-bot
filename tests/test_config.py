import pytest

from config import ConfigError, load_config, parse_user_ids

TOKEN = "123456789:AAFakeTokenForTestingPurposesOnly123"

VARS = [
    "BOT_TOKEN", "ALLOWED_USER_IDS", "TELEGRAM_API_BASE_URL", "TELEGRAM_LOCAL_MODE", "MAX_FILE_SIZE_MB",
    "MAX_CONCURRENT_DOWNLOADS", "LOG_LEVEL",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for v in VARS:
        monkeypatch.delenv(v, raising=False)


def test_parse_user_ids():
    assert parse_user_ids("123, 456;789") == frozenset({123, 456, 789})
    with pytest.raises(ConfigError):
        parse_user_ids("@username")


def test_missing_token(monkeypatch):
    monkeypatch.setenv("ALLOWED_USER_IDS", "1")
    with pytest.raises(ConfigError):
        load_config(None)


def test_missing_allowed_users(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    with pytest.raises(ConfigError):
        load_config(None)


def test_defaults(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    monkeypatch.setenv("ALLOWED_USER_IDS", "42")
    cfg = load_config(None)
    assert cfg.allowed_user_ids == frozenset({42})
    assert cfg.max_file_size_mb == 49
    assert cfg.max_file_size_bytes == 49 * 1024 * 1024
    assert not cfg.uses_local_api


def test_standard_api_rejects_huge_limit(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    monkeypatch.setenv("ALLOWED_USER_IDS", "42")
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "500")
    with pytest.raises(ConfigError):
        load_config(None)


def test_local_api_allows_large_files(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    monkeypatch.setenv("ALLOWED_USER_IDS", "42")
    monkeypatch.setenv("TELEGRAM_API_BASE_URL", "http://telegram-bot-api:8081")
    monkeypatch.setenv("TELEGRAM_LOCAL_MODE", "true")
    cfg = load_config(None)
    assert cfg.uses_local_api and cfg.local_mode
    assert cfg.max_file_size_mb == 1990
