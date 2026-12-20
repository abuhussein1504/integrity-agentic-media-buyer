"""'Still working' notice in Telegram, shortened history, and the model speed settings."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.methods import SendMessage
from pydantic_ai.messages import TextPart, UserPromptPart

from app.agent import model_provider
from app.bot.handlers import messages
from app.db.repositories import chat
from app.security.identity import CurrentUser
from tests.factories import make_tenant, make_user
from tests.integration.test_bot import (
    FakeSessionContext,
    fake_message,
    no_typing_indicator,
    register,
)


@pytest.fixture(name="db")
def _db_fixture(session, monkeypatch):
    monkeypatch.setattr(messages, "SessionLocal", FakeSessionContext(session))
    return session


@pytest.fixture(name="quiet_typing")
def _quiet_typing_fixture(monkeypatch):
    monkeypatch.setattr(
        messages, "ChatActionSender", SimpleNamespace(typing=no_typing_indicator)
    )


async def test_slow_answer_gets_one_still_working_notice(db, monkeypatch, quiet_typing):
    await register(db)
    monkeypatch.setattr(messages, "SLOW_AFTER_SECONDS", 0.01)

    async def slow(session, user, text, outbox):
        await asyncio.sleep(0.1)
        return "the answer"

    monkeypatch.setattr(messages, "handle_message", slow)
    message = fake_message("hi")
    await messages.on_text(message, bot=cast(Bot, None))
    texts = [call.args[0] for call in message.answer.await_args_list]
    assert texts[0] == messages.SLOW_NOTICE and texts.count(messages.SLOW_NOTICE) == 1
    assert texts[-1] == "the answer"


async def test_fast_answer_gets_no_notice(db, monkeypatch, quiet_typing):
    await register(db)
    monkeypatch.setattr(messages, "SLOW_AFTER_SECONDS", 0.2)
    monkeypatch.setattr(messages, "handle_message", AsyncMock(return_value="quick"))
    message = fake_message("hi")
    await messages.on_text(message, bot=cast(Bot, None))
    await asyncio.sleep(0.3)
    assert [call.args[0] for call in message.answer.await_args_list] == ["quick"]


async def test_notice_that_cannot_be_sent_does_not_break_the_answer(db, monkeypatch, quiet_typing):
    await register(db)
    monkeypatch.setattr(messages, "SLOW_AFTER_SECONDS", 0.01)

    async def slow(session, user, text, outbox):
        await asyncio.sleep(0.1)
        return "the answer"

    monkeypatch.setattr(messages, "handle_message", slow)
    message = fake_message("hi")
    message.answer = AsyncMock(
        side_effect=[TelegramAPIError(method=SendMessage(chat_id=1, text="hi"), message="x"), None]
    )
    await messages.on_text(message, bot=cast(Bot, None))
    assert message.answer.await_count == 2


async def test_old_long_messages_are_shortened_in_the_history(session):
    tenant = await make_tenant(session)
    user: CurrentUser = await make_user(session, tenant)
    conversation = await chat.start_new_conversation(session, user)

    long_text = "x" * 5000
    await chat.add_message(session, conversation, "user", "short question", datetime.now(UTC))
    await chat.add_message(session, conversation, "assistant", long_text, datetime.now(UTC))
    await session.flush()
    history = await chat.load_history(session, conversation.id, 6)
    answer_part = history[1].parts[0]
    assert isinstance(answer_part, TextPart)
    assert len(answer_part.content) < 1100 and answer_part.content.endswith("(shortened)")
    question_part = history[0].parts[0]
    assert isinstance(question_part, UserPromptPart)
    assert question_part.content == "short question"


def test_model_settings_limit_thinking_and_answer_size():
    assert model_provider.AGENT_SETTINGS.get("groq_reasoning_effort") == "low"
    agent_max = model_provider.AGENT_SETTINGS.get("max_tokens")
    extractor_max = model_provider.EXTRACTOR_SETTINGS.get("max_tokens")
    assert agent_max is not None and agent_max >= 1000
    assert extractor_max is not None and extractor_max <= 500
