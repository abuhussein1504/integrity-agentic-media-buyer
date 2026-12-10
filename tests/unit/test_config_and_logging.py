import logging

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.session import get_session
from app.limits import LIMITS_PATH, Limits, get_limits
from app.logging_setup import setup_logging


def test_settings_come_from_the_environment():
    settings = get_settings()
    assert settings.model_name == "test-model"
    assert settings.database_url.endswith("_test")


def test_secrets_are_hidden_when_printed():
    settings = get_settings()
    assert "test-model-key" not in repr(settings)
    assert "test-search-key" not in str(settings)
    assert settings.model_api_key.get_secret_value() == "test-model-key"


def test_settings_are_cached():
    assert get_settings() is get_settings()


def test_missing_required_setting_is_an_error(monkeypatch):
    monkeypatch.delenv("MODEL_NAME")
    with pytest.raises(ValueError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_limits_file_matches_the_defaults():
    from_file = get_limits()
    assert from_file == Limits.model_validate(
        __import__("yaml").safe_load(LIMITS_PATH.read_text(encoding="utf-8"))
    )
    assert from_file.messages_per_minute > 0
    assert from_file.fetch_max_bytes > from_file.web_page_max_chars


def test_setup_logging_quiets_httpx(monkeypatch):
    calls = []
    monkeypatch.setattr(logging, "basicConfig", lambda **kw: calls.append(kw))
    setup_logging()
    assert calls[0]["level"] == "INFO"
    assert logging.getLogger("httpx").level == logging.WARNING


async def test_get_session_gives_an_async_session():
    session = await get_session()
    try:
        assert isinstance(session, AsyncSession)
    finally:
        await session.close()
