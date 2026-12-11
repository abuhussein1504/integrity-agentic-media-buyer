"""Telegram handlers, routing and start-up. No network: Telegram calls go to a fake session."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.filters import CommandObject
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update
from aiogram.types import User as TelegramUser
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import main as main_module
from app.bot import telegram
from app.bot.handlers import commands, messages, onboarding
from app.bot.handlers.common import NOT_REGISTERED, user_from_message
from app.db.models import AuditLog, Conversation, User, UserIdentity
from app.db.repositories import memory
from app.db.repositories import users as users_repo
from tests.factories import make_tenant


class FakeSessionContext:
    """Stands in for SessionLocal(): hands out the test session and never closes it."""

    def __init__(self, session):
        self.session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def db(session, monkeypatch):
    factory = FakeSessionContext(session)
    for module in (commands, messages, onboarding):
        monkeypatch.setattr(module, "SessionLocal", factory)
    onboarding.join_limiter._events.clear()
    yield session
    onboarding.join_limiter._events.clear()


async def register(
    session,
    telegram_id: str = "111",
    role: str = "account_manager",
    name: str = "Sara",
    tenant: Any = None,
):
    tenant = tenant or await make_tenant(session)
    user = User(tenant_id=tenant.id, full_name=name, role=role)
    session.add(user)
    await session.flush()
    session.add(UserIdentity(user_id=user.id, provider="telegram", external_id=telegram_id))
    await session.flush()
    return user


def fake_message(
    text: str = "hello",
    telegram_id: int = 111,
    first: str = "Sara",
    last: str | None = None,
    chat_id: int = 1,
) -> Any:
    return SimpleNamespace(
        text=text,
        from_user=SimpleNamespace(id=telegram_id, first_name=first, last_name=last),
        chat=SimpleNamespace(id=chat_id),
        answer=AsyncMock(),
    )


def last_answer(message) -> str:
    return message.answer.await_args.args[0]


# ---- helpers ----------------------------------------------------------------------------------


async def test_user_from_message_finds_the_registered_user(db):
    await register(db, "111")
    found = await user_from_message(db, fake_message(telegram_id=111))
    assert found is not None
    assert found.full_name == "Sara"
    assert await user_from_message(db, fake_message(telegram_id=999)) is None


async def test_user_from_message_without_sender(db):
    message = fake_message()
    message.from_user = None
    assert await user_from_message(db, message) is None


# ---- onboarding -------------------------------------------------------------------------------


async def test_id_command_shows_the_telegram_id(db):
    message = fake_message(telegram_id=8337970039)
    await onboarding.show_id(message)
    assert last_answer(message) == "Your Telegram id is: 8337970039"


async def test_id_command_without_sender_says_nothing(db):
    message = fake_message()
    message.from_user = None
    await onboarding.show_id(message)
    message.answer.assert_not_awaited()


async def test_start_greets_a_known_user(db):
    await register(db, "111", name="Sara Demo")
    message = fake_message()
    await onboarding.start(message, CommandObject(command="start"))
    assert "Hi Sara Demo" in last_answer(message)


async def test_start_welcomes_a_stranger_and_explains_how_to_join(db):
    message = fake_message(telegram_id=555)
    await onboarding.start(message, CommandObject(command="start"))
    assert "Welcome" in last_answer(message) and NOT_REGISTERED in last_answer(message)


async def test_start_with_a_code_joins(db):
    tenant = await make_tenant(db)
    invite = await users_repo.create_invite(db, tenant.id, "campaign_manager", hours=1)
    message = fake_message(telegram_id=555, first="Omar", last="Demo")
    await onboarding.start(message, CommandObject(command="start", args=invite.code))
    assert "Welcome, Omar Demo! You joined as campaign manager." in last_answer(message)


async def test_join_without_a_code_explains_the_command(db):
    message = fake_message()
    await onboarding.join(message, CommandObject(command="join", args=None))
    assert last_answer(message) == "Please send: /join YOUR_CODE"


async def test_join_creates_the_user_and_audits_it(db):
    tenant = await make_tenant(db)
    invite = await users_repo.create_invite(db, tenant.id, "account_manager", hours=1)
    message = fake_message(telegram_id=555, first="Omar")
    await onboarding.join(message, CommandObject(command="join", args=f" {invite.code} "))

    assert "You joined as account manager" in last_answer(message)
    assert "access to your clients" in last_answer(message)
    joined = await users_repo.get_current_user(db, "telegram", "555")
    assert joined is not None
    assert joined.full_name == "Omar"
    row = (
        await db.execute(select(AuditLog).where(AuditLog.action == "user.joined"))
    ).scalar_one()
    assert row.details == {"role": "account_manager"}


@pytest.mark.parametrize("state", ["wrong", "used", "expired"])
async def test_every_bad_code_gets_the_same_answer(db, state):
    tenant = await make_tenant(db)
    invite = await users_repo.create_invite(db, tenant.id, "account_manager", hours=1)
    code = "wrong-code"
    if state == "used":
        await users_repo.redeem_invite(db, invite.code, "700", "Someone")
        code = invite.code
    elif state == "expired":
        invite.expires_at = datetime(2020, 1, 1, tzinfo=UTC)
        await db.flush()
        code = invite.code

    message = fake_message(telegram_id=556)
    await onboarding.join(message, CommandObject(command="join", args=code))
    assert last_answer(message) == onboarding.BAD_CODE  # nothing tells which case it was


async def test_registered_user_joining_again_is_told_so(db):
    tenant = await make_tenant(db)
    await register(db, "111", tenant=tenant)
    invite = await users_repo.create_invite(db, tenant.id, "admin", hours=1)
    message = fake_message(telegram_id=111)
    await onboarding.join(message, CommandObject(command="join", args=invite.code))
    assert last_answer(message) == "You are already registered, Sara."


async def test_code_guessing_is_rate_limited(db):
    message = fake_message(telegram_id=557)
    for _ in range(5):
        await onboarding.join(message, CommandObject(command="join", args="guess"))
        assert last_answer(message) == onboarding.BAD_CODE
    await onboarding.join(message, CommandObject(command="join", args="guess"))
    assert "Too many attempts" in last_answer(message)


async def test_join_database_error_gets_a_polite_answer(db, monkeypatch):
    async def conflict(*args, **kwargs):
        raise IntegrityError("insert", {}, Exception("duplicate"))

    monkeypatch.setattr(onboarding, "redeem_invite", conflict)
    message = fake_message(telegram_id=558)
    await onboarding.join(message, CommandObject(command="join", args="code"))
    assert "could not add you" in last_answer(message)


async def test_join_without_sender_does_nothing(db):
    message = fake_message()
    message.from_user = None
    await onboarding._join(message, "code")
    message.answer.assert_not_awaited()


# ---- commands ---------------------------------------------------------------------------------


async def test_help_lists_the_commands(db):
    message = fake_message()
    await commands.help_command(message)
    for command in ("/memory", "/forget", "/new", "/id"):
        assert command in last_answer(message)


async def test_memory_command_shows_saved_preferences(db):
    user = await register(db)
    await memory.set_memory(db, user.id, "language", "English")
    message = fake_message()
    await commands.memory_command(message)
    assert "- language: English" in last_answer(message)


async def test_memory_command_when_nothing_is_saved(db):
    await register(db)
    message = fake_message()
    await commands.memory_command(message)
    assert "nothing saved yet" in last_answer(message)


async def test_forget_clears_only_my_preferences_and_audits(db):
    mine = await register(db, "111", name="Sara")
    other = await register(db, "222", name="Omar", tenant=SimpleNamespace(id=mine.tenant_id))
    await memory.set_memory(db, mine.id, "language", "English")
    await memory.set_memory(db, other.id, "language", "French")

    message = fake_message(telegram_id=111)
    await commands.forget_command(message)

    assert "cleared" in last_answer(message)
    assert await memory.get_memories(db, mine.id) == {}
    assert await memory.get_memories(db, other.id) == {"language": "French"}
    assert (
        await db.execute(select(AuditLog).where(AuditLog.action == "memory.cleared"))
    ).scalar_one().user_id == mine.id


async def test_new_command_starts_a_new_conversation(db):
    user = await register(db)
    message = fake_message()
    await commands.new_command(message)
    assert "Started a new conversation" in last_answer(message)
    rows = (await db.execute(select(Conversation).where(Conversation.user_id == user.id))).all()
    assert len(rows) == 1


@pytest.mark.parametrize(
    "handler", [commands.memory_command, commands.forget_command, commands.new_command]
)
async def test_commands_need_a_registered_user(db, handler):
    message = fake_message(telegram_id=999)
    await handler(message)
    assert last_answer(message) == NOT_REGISTERED


# ---- plain messages ---------------------------------------------------------------------------


@asynccontextmanager
async def no_typing_indicator(**kwargs):
    yield


@pytest.fixture
def quiet_typing(monkeypatch):
    monkeypatch.setattr(
        messages, "ChatActionSender", SimpleNamespace(typing=no_typing_indicator)
    )


async def test_text_message_is_answered_by_the_agent(db, monkeypatch, quiet_typing):
    await register(db)
    handle = AsyncMock(return_value="You have **2** clients")
    monkeypatch.setattr(messages, "handle_message", handle)
    message = fake_message("show me my clients")

    await messages.on_text(message, bot=cast(Bot, None))

    assert handle.await_args is not None
    assert handle.await_args.args[2] == "show me my clients"
    assert last_answer(message) == "You have <b>2</b> clients"


async def test_unknown_person_never_reaches_the_agent(db, monkeypatch, quiet_typing):
    handle = AsyncMock()
    monkeypatch.setattr(messages, "handle_message", handle)
    message = fake_message(telegram_id=999)
    await messages.on_text(message, bot=cast(Bot, None))
    assert last_answer(message) == NOT_REGISTERED
    handle.assert_not_awaited()


async def test_message_without_sender_or_text_is_ignored(db, monkeypatch, quiet_typing):
    handle = AsyncMock()
    monkeypatch.setattr(messages, "handle_message", handle)
    for broken in (
        cast(Any, SimpleNamespace(from_user=None, text="x", answer=AsyncMock())),
        cast(Any, SimpleNamespace(from_user=SimpleNamespace(id=1), text="", answer=AsyncMock())),
    ):
        await messages.on_text(broken, bot=cast(Bot, None))
        broken.answer.assert_not_awaited()
    handle.assert_not_awaited()


async def test_one_message_at_a_time_per_person(db, monkeypatch, quiet_typing):
    await register(db, "111")
    events: list[str] = []

    async def slow(session, user, text, outbox):
        events.append(f"start {text}")
        await asyncio.sleep(0.05)
        events.append(f"end {text}")
        return "ok"

    monkeypatch.setattr(messages, "handle_message", slow)
    await asyncio.gather(
        messages.on_text(fake_message("one"), bot=cast(Bot, None)),
        messages.on_text(fake_message("two"), bot=cast(Bot, None)),
    )
    assert events in (
        ["start one", "end one", "start two", "end two"],
        ["start two", "end two", "start one", "end one"],
    )


async def test_unknown_command_and_non_text_messages(db):
    unknown = fake_message("/dance")
    await messages.on_unknown_command(unknown)
    assert "Use /help" in last_answer(unknown)

    other = fake_message()
    await messages.on_other(other)
    assert "text messages only" in last_answer(other)


# ---- routing through the real dispatcher ------------------------------------------------------


class FakeTelegramSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent: list[SendMessage] = []

    async def close(self):
        pass

    async def make_request(self, bot, method, timeout=None):
        assert isinstance(method, SendMessage)
        assert isinstance(method.chat_id, int)
        self.sent.append(method)
        return Message(
            message_id=len(self.sent),
            date=datetime.now(UTC),
            chat=Chat(id=method.chat_id, type="private"),
            text=method.text,
        )

    async def stream_content(self, *args, **kwargs):
        yield b""


def update(text, chat_type="private", user_id=111, update_id=1) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(UTC),
            chat=Chat(id=user_id, type=chat_type),
            from_user=TelegramUser(id=user_id, is_bot=False, first_name="Sara"),
            text=text,
        ),
    )


@pytest.fixture(autouse=True)
def detach_routers():
    """The routers are module-level objects and aiogram lets one router join only one
    dispatcher. The real app builds the dispatcher once; tests build it several times."""
    for router in (onboarding.router, commands.router, messages.router):
        router._parent_router = None
    yield
    for router in (onboarding.router, commands.router, messages.router):
        router._parent_router = None


@pytest.fixture
def routed(db, monkeypatch, quiet_typing):
    fake = FakeTelegramSession()
    bot = Bot(token="123456:TEST-TOKEN", session=fake)
    monkeypatch.setattr(messages, "handle_message", AsyncMock(return_value="agent answer"))
    return telegram.build_dispatcher(), bot, fake


async def test_commands_go_to_their_handlers_not_to_the_agent(routed, db):
    dp, bot, fake = routed
    await register(db, "111")
    await dp.feed_update(bot, update("/help"))
    assert fake.sent[-1].text.startswith("I help you with your clients")
    assert isinstance(messages.handle_message, AsyncMock)
    messages.handle_message.assert_not_awaited()


async def test_plain_text_goes_to_the_agent(routed, db):
    dp, bot, fake = routed
    await register(db, "111")
    await dp.feed_update(bot, update("show me my clients"))
    assert fake.sent[-1].text == "agent answer"


async def test_unknown_commands_are_answered(routed):
    dp, bot, fake = routed
    await dp.feed_update(bot, update("/dance"))
    assert "I don't know that command" in fake.sent[-1].text


async def test_group_chats_are_ignored(routed, db):
    dp, bot, fake = routed
    await register(db, "111")
    await dp.feed_update(bot, update("hello", chat_type="group"))
    await dp.feed_update(bot, update("/help", chat_type="supergroup", update_id=2))
    assert fake.sent == []


# ---- start-up ---------------------------------------------------------------------------------


def test_menu_has_only_real_commands():
    names = {c.command for c in telegram.MENU}
    assert names == {"help", "memory", "forget", "new", "join", "id"}
    assert all(c.description for c in telegram.MENU)


def test_build_bot_uses_the_configured_token():
    assert telegram.build_bot().token == "123456:TEST-TOKEN"


def test_build_bot_refuses_an_empty_token(monkeypatch):
    class Empty:
        class telegram_bot_token:
            @staticmethod
            def get_secret_value():
                return ""

    monkeypatch.setattr(telegram, "get_settings", lambda: Empty)
    with pytest.raises(RuntimeError, match="TELEGRAM_BOT_TOKEN"):
        telegram.build_bot()


def test_dispatcher_has_the_three_routers_in_order():
    names = [router.name for router in telegram.build_dispatcher().sub_routers]
    assert names == ["onboarding", "commands", "messages"]


async def test_run_bot_sets_menu_clears_old_updates_and_closes(monkeypatch):
    bot = SimpleNamespace(
        set_my_commands=AsyncMock(),
        delete_webhook=AsyncMock(),
        session=SimpleNamespace(close=AsyncMock()),
    )
    dp = SimpleNamespace(start_polling=AsyncMock())
    monkeypatch.setattr(telegram, "build_bot", lambda: bot)
    monkeypatch.setattr(telegram, "build_dispatcher", lambda: dp)

    await telegram.run_bot()

    bot.set_my_commands.assert_awaited_once_with(telegram.MENU)
    bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=True)
    dp.start_polling.assert_awaited_once_with(bot)
    bot.session.close.assert_awaited_once()


async def test_run_bot_closes_the_session_even_when_polling_crashes(monkeypatch):
    bot = SimpleNamespace(
        set_my_commands=AsyncMock(),
        delete_webhook=AsyncMock(),
        session=SimpleNamespace(close=AsyncMock()),
    )
    dp = SimpleNamespace(start_polling=AsyncMock(side_effect=RuntimeError("network")))
    monkeypatch.setattr(telegram, "build_bot", lambda: bot)
    monkeypatch.setattr(telegram, "build_dispatcher", lambda: dp)
    with pytest.raises(RuntimeError):
        await telegram.run_bot()
    bot.session.close.assert_awaited_once()


async def test_main_starts_the_bot_and_always_releases_the_database(monkeypatch):
    run, dispose = AsyncMock(), AsyncMock()
    monkeypatch.setattr(main_module, "run_bot", run)
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)
    monkeypatch.setattr(main_module, "engine", SimpleNamespace(dispose=dispose))
    await main_module.main()
    run.assert_awaited_once()
    dispose.assert_awaited_once()


async def test_main_disposes_the_database_when_the_bot_crashes(monkeypatch):
    dispose = AsyncMock()
    monkeypatch.setattr(main_module, "run_bot", AsyncMock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)
    monkeypatch.setattr(main_module, "engine", SimpleNamespace(dispose=dispose))
    with pytest.raises(RuntimeError):
        await main_module.main()
    dispose.assert_awaited_once()
