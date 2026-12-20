"""Brief with a Word file: skill -> client data -> build_report -> file sent with the answer."""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendDocument
from docx import Document
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import select

from app.agent import core, runner
from app.agent.deps import OutgoingFile
from app.bot.handlers import messages
from app.db.models import File
from app.db.repositories import research as research_repo
from tests.factories import make_customer, make_tenant, make_user
from tests.helpers import scripted_model, text_reply, tool_call
from tests.integration.test_bot import (
    FakeSessionContext,
    fake_message,
    last_answer,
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

SECTIONS: list[dict[str, Any]] = [
    {"heading": "Who they are", "paragraphs": ["Food company."], "bullets": ["Active"]},
    {"heading": "Public updates", "bullets": ["Opened a factory"]},
]


async def no_preferences(text, allowed, current):
    return [], 0, 0


def use_model(monkeypatch, model):
    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: model)
    monkeypatch.setattr(runner, "extract_preferences", no_preferences)


async def test_brief_creates_a_file_and_returns_it_in_the_outbox(session, monkeypatch):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant, name="Sara Demo")
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await research_repo.add_finding(
        session, sara, "News", "Opened a factory", "https://a.com/1", "News", customer.id
    )
    use_model(
        monkeypatch,
        scripted_model(
            tool_call("load_skill", name="client-brief"),
            tool_call("get_customer", customer_id=str(customer.id)),
            tool_call("recent_findings", client="Nile Foods", days=30),
            tool_call(
                "build_report",
                kind="brief",
                clients=["Nile Foods"],
                title="Nile Foods brief",
                sections=SECTIONS,
                sources=[{"title": "News", "url": "https://a.com/1"}],
            ),
            text_reply("The brief is attached. Nile Foods opened a factory."),
        ),
    )

    outbox: list[OutgoingFile] = []
    answer = await runner.handle_message(session, sara, "Make a brief about Nile Foods", outbox)
    core.build_agent.cache_clear()

    assert answer == "The brief is attached. Nile Foods opened a factory."
    [file] = outbox
    assert file.path.is_file() and file.filename.startswith("client-brief_nile-foods_")
    texts = [p.text for p in Document(str(file.path)).paragraphs]
    assert "Nile Foods brief" in texts and "Opened a factory" in texts
    assert (await session.execute(select(File))).scalar_one().filename == file.filename


async def test_a_retry_does_not_send_the_file_twice(session, monkeypatch):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    build = tool_call(
        "build_report", kind="brief", clients=["Nile Foods"], title="T", sections=SECTIONS
    )
    calls = []

    def respond(messages_, info):
        calls.append(1)
        if len(calls) == 1:
            return build  # attempt 1 makes a file ...
        if len(calls) == 2:
            raise RuntimeError("429 too many tokens")  # ... then the model fails
        if len(calls) == 3:
            return build  # attempt 2 makes it again
        return text_reply("Done, the file is attached.")

    use_model(monkeypatch, FunctionModel(respond))
    outbox: list[OutgoingFile] = []
    answer = await runner.handle_message(session, sara, "brief please", outbox)
    core.build_agent.cache_clear()

    assert answer == "Done, the file is attached."
    assert len(outbox) == 1


async def test_a_failed_run_sends_no_files(session, monkeypatch):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    build = tool_call(
        "build_report", kind="brief", clients=["Nile Foods"], title="T", sections=SECTIONS
    )
    steps: Iterator[ModelResponse | Exception] = iter(
        [build, RuntimeError("model down"), build, RuntimeError("model down")]
    )

    def respond(messages_, info):
        step = next(steps)
        if isinstance(step, Exception):
            raise step
        return step

    use_model(monkeypatch, FunctionModel(respond))
    outbox: list[OutgoingFile] = []
    assert await runner.handle_message(session, sara, "brief", outbox) == runner.FAILED
    core.build_agent.cache_clear()
    assert outbox == []


async def test_files_are_optional_for_callers_that_do_not_pass_an_outbox(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    use_model(monkeypatch, scripted_model(text_reply("Hello")))
    assert await runner.handle_message(session, sara, "hi") == "Hello"
    core.build_agent.cache_clear()


# ---- Telegram side ----------------------------------------------------------------------------


def handle_that_makes_a_file(path: Path):
    async def handle(session, user, text, outbox):
        outbox.append(OutgoingFile(path=path, filename="brief.docx", caption="Nile Foods brief"))
        return "The brief is attached."

    return handle


@pytest.fixture
def docx_file(tmp_path):
    path = tmp_path / "brief.docx"
    path.write_bytes(b"fake docx bytes")
    return path


async def test_the_bot_sends_the_text_then_the_file(db, monkeypatch, quiet_typing, docx_file):
    await register(db)
    monkeypatch.setattr(messages, "handle_message", handle_that_makes_a_file(docx_file))
    message = fake_message("brief for Nile Foods")
    message.answer_document = AsyncMock()

    await messages.on_text(message, bot=cast(Bot, None))

    assert last_answer(message) == "The brief is attached."
    sent = message.answer_document.await_args
    assert sent is not None
    assert sent.args[0].filename == "brief.docx"
    assert sent.kwargs == {"caption": "Nile Foods brief"}


async def test_the_bot_tells_the_user_when_the_file_cannot_be_sent(
    db, monkeypatch, quiet_typing, docx_file
):
    await register(db)
    monkeypatch.setattr(messages, "handle_message", handle_that_makes_a_file(docx_file))
    message = fake_message("brief")
    error = TelegramBadRequest(method=SendDocument(chat_id=1, document="x"), message="too big")
    message.answer_document = AsyncMock(side_effect=error)

    await messages.on_text(message, bot=cast(Bot, None))

    assert last_answer(message) == "I made the file but could not send it. Please try again."


async def test_a_file_that_vanished_is_reported_not_raised(db, monkeypatch, quiet_typing, tmp_path):
    await register(db)
    monkeypatch.setattr(
        messages, "handle_message", handle_that_makes_a_file(tmp_path / "missing.docx")
    )
    message = fake_message("brief")
    message.answer_document = AsyncMock(side_effect=FileNotFoundError("gone"))
    await messages.on_text(message, bot=cast(Bot, None))
    assert "could not send it" in last_answer(message)


async def test_plain_answers_send_no_documents(db, monkeypatch, quiet_typing):
    await register(db)
    monkeypatch.setattr(messages, "handle_message", AsyncMock(return_value="Hello"))
    message = fake_message("hi")
    message.answer_document = AsyncMock()
    await messages.on_text(message, bot=cast(Bot, None))
    message.answer_document.assert_not_awaited()
