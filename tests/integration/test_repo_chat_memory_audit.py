from datetime import UTC, datetime, timedelta

from pydantic_ai.messages import ModelMessage, TextPart, UserPromptPart
from sqlalchemy import select

from app.db.models import AuditLog, UsageLog
from app.db.repositories import chat, memory
from app.db.repositories.audit import log_action, log_usage
from tests.factories import make_tenant, make_user


def at(minutes_ago: int) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=minutes_ago)


def _text_contents(history: list[ModelMessage]) -> list[str]:
    contents: list[str] = []
    for msg in history:
        part = msg.parts[0]
        assert isinstance(part, (UserPromptPart, TextPart))
        assert isinstance(part.content, str)
        contents.append(part.content)
    return contents


# ---- conversations and history -------------------------------------------------------------


async def test_first_message_creates_a_conversation(session):
    user = await make_user(session, await make_tenant(session))
    conversation = await chat.get_or_create_conversation(session, user, idle_hours=12)
    assert conversation.user_id == user.id


async def test_recent_conversation_is_reused(session):
    user = await make_user(session, await make_tenant(session))
    first = await chat.get_or_create_conversation(session, user, 12)
    again = await chat.get_or_create_conversation(session, user, 12)
    assert again.id == first.id


async def test_idle_conversation_is_replaced(session):
    user = await make_user(session, await make_tenant(session))
    first = await chat.get_or_create_conversation(session, user, 12)
    first.last_message_at = datetime.now(UTC) - timedelta(hours=13)
    await session.flush()
    second = await chat.get_or_create_conversation(session, user, 12)
    assert second.id != first.id


async def test_users_never_share_conversations(session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    a = await chat.get_or_create_conversation(session, sara, 12)
    b = await chat.get_or_create_conversation(session, omar, 12)
    assert a.id != b.id


async def test_new_conversation_command_starts_a_fresh_history(session):
    user = await make_user(session, await make_tenant(session))
    old = await chat.get_or_create_conversation(session, user, 12)
    await chat.add_message(session, old, "user", "old question", at(5))
    fresh = await chat.start_new_conversation(session, user)

    current = await chat.get_or_create_conversation(session, user, 12)
    assert current.id == fresh.id
    assert await chat.load_history(session, current.id, 10) == []


async def test_add_message_updates_last_message_time(session):
    user = await make_user(session, await make_tenant(session))
    conversation = await chat.get_or_create_conversation(session, user, 12)
    moment = at(1)
    await chat.add_message(session, conversation, "user", "hi", moment)
    assert conversation.last_message_at == moment


async def test_history_is_oldest_first_and_has_the_right_roles(session):
    user = await make_user(session, await make_tenant(session))
    conversation = await chat.get_or_create_conversation(session, user, 12)
    await chat.add_message(session, conversation, "user", "question", at(3))
    await chat.add_message(session, conversation, "assistant", "answer", at(2))
    await chat.add_message(session, conversation, "user", "follow up", at(1))

    history = await chat.load_history(session, conversation.id, 10)
    contents = _text_contents(history)
    kinds = [m.kind for m in history]
    assert contents == ["question", "answer", "follow up"]
    assert kinds == ["request", "response", "request"]


async def test_history_keeps_only_the_newest_messages_and_starts_with_the_user(session):
    user = await make_user(session, await make_tenant(session))
    conversation = await chat.get_or_create_conversation(session, user, 12)
    await chat.add_message(session, conversation, "user", "q1", at(6))
    await chat.add_message(session, conversation, "assistant", "a1", at(5))
    await chat.add_message(session, conversation, "user", "q2", at(4))
    await chat.add_message(session, conversation, "assistant", "a2", at(3))

    history = await chat.load_history(session, conversation.id, 3)  # a1, q2, a2 -> drop a1
    assert _text_contents(history) == ["q2", "a2"]


# ---- memory ---------------------------------------------------------------------------------


async def test_memory_is_saved_and_read_back(session):
    user = await make_user(session, await make_tenant(session))
    await memory.set_memory(session, user.id, "language", "English")
    await memory.set_memory(session, user.id, "answer_style", "short")
    assert await memory.get_memories(session, user.id) == {
        "language": "English",
        "answer_style": "short",
    }


async def test_saving_the_same_category_replaces_the_value(session):
    user = await make_user(session, await make_tenant(session))
    await memory.set_memory(session, user.id, "language", "English")
    await memory.set_memory(session, user.id, "language", "French")
    assert await memory.get_memories(session, user.id) == {"language": "French"}


async def test_memory_is_private_to_each_user(session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    await memory.set_memory(session, sara.id, "language", "English")
    assert await memory.get_memories(session, omar.id) == {}


async def test_clear_memories_only_clears_one_user(session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    await memory.set_memory(session, sara.id, "language", "English")
    await memory.set_memory(session, omar.id, "language", "French")
    await memory.clear_memories(session, sara.id)
    assert await memory.get_memories(session, sara.id) == {}
    assert await memory.get_memories(session, omar.id) == {"language": "French"}


# ---- audit and usage --------------------------------------------------------------------------


async def test_log_action_writes_who_what_and_target(session):
    user = await make_user(session, await make_tenant(session))
    await log_action(
        session, user, "tool.get_customer", target_type="customer", target_id="42", details={"a": 1}
    )
    await session.flush()
    row = (await session.execute(select(AuditLog))).scalar_one()
    assert (row.user_id, row.tenant_id) == (user.id, user.tenant_id)
    assert (row.action, row.target_type, row.target_id) == ("tool.get_customer", "customer", "42")
    assert row.details == {"a": 1}


async def test_log_action_defaults_are_empty(session):
    user = await make_user(session, await make_tenant(session))
    await log_action(session, user, "memory.cleared")
    await session.flush()
    row = (await session.execute(select(AuditLog))).scalar_one()
    assert (row.target_type, row.target_id, row.details) == (None, None, {})


async def test_log_usage_writes_token_counts(session):
    user = await make_user(session, await make_tenant(session))
    await log_usage(session, user, "some-model", 100, 25)
    await session.flush()
    row = (await session.execute(select(UsageLog))).scalar_one()
    assert (row.model_name, row.input_tokens, row.output_tokens) == ("some-model", 100, 25)
