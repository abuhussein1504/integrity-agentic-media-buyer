"""handle_message: limits, saved preferences, history, usage, retries and failures."""

from pydantic_ai.messages import ModelRequest
from sqlalchemy import select

from app.agent import core, runner
from app.agent.runner import FAILED, TOO_FAST, TOO_LONG, handle_message, looks_like_tool_call
from app.db.models import AuditLog, Message, UsageLog
from app.db.repositories import memory
from app.memory.preferences import PreferenceUpdate
from app.security.rate_limit import message_limiter
from tests.factories import make_tenant, make_user
from tests.helpers import scripted_model, text_reply


async def no_preferences(text, allowed, current):
    return [], 0, 0


def use_model(monkeypatch, model, preferences=no_preferences):
    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: model)
    monkeypatch.setattr(runner, "extract_preferences", preferences)


async def stored_messages(session):
    await session.flush()
    rows = (await session.execute(select(Message).order_by(Message.created_at))).scalars()
    return [(m.role, m.content) for m in rows]


def test_tool_calls_written_as_text_are_detected():
    assert looks_like_tool_call('{"name": "find_customer", "arguments": {"query": "a"}}')
    assert looks_like_tool_call('  {"name":"x","arguments":{}}  ')
    assert not looks_like_tool_call("Here are your clients")
    assert not looks_like_tool_call('{"name": "Nile Foods"}')


async def test_answer_is_returned_and_both_messages_are_saved(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    use_model(monkeypatch, scripted_model(text_reply("Hello Sara!")))

    assert await handle_message(session, sara, "Hi") == "Hello Sara!"
    assert await stored_messages(session) == [("user", "Hi"), ("assistant", "Hello Sara!")]
    core.build_agent.cache_clear()


async def test_second_message_sees_the_first_in_its_history(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    seen_history = []

    def respond(messages, info):
        seen_history.append(len(messages))
        return text_reply("ok")

    from pydantic_ai.models.function import FunctionModel

    use_model(monkeypatch, FunctionModel(respond))
    await handle_message(session, sara, "first")
    await handle_message(session, sara, "second")
    assert seen_history == [1, 3]  # second call: first question + first answer + new question
    core.build_agent.cache_clear()


async def test_usage_is_recorded(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    use_model(monkeypatch, scripted_model(text_reply("Hi")))
    await handle_message(session, sara, "Hi")
    await session.flush()
    usage = (await session.execute(select(UsageLog))).scalars().all()
    assert len(usage) == 1
    assert usage[0].model_name == "test-model" and usage[0].user_id == sara.id
    core.build_agent.cache_clear()


async def test_too_many_messages_are_refused_before_any_work(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    use_model(monkeypatch, scripted_model(*[text_reply("ok")] * 20))
    answers = [await handle_message(session, sara, f"m{i}") for i in range(11)]
    assert answers[:10] == ["ok"] * 10
    assert answers[10] == TOO_FAST
    assert len(await stored_messages(session)) == 20  # the refused one was not stored
    core.build_agent.cache_clear()


async def test_too_long_messages_are_refused(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    use_model(monkeypatch, scripted_model())
    assert await handle_message(session, sara, "x" * 4001) == TOO_LONG
    assert await stored_messages(session) == []
    core.build_agent.cache_clear()


async def test_stated_preference_is_saved_and_audited(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def says_english(text, allowed, current):
        assert "language" in allowed
        return [PreferenceUpdate(category="language", value="Always answer in English")], 30, 5

    use_model(monkeypatch, scripted_model(text_reply("Done")), says_english)
    await handle_message(session, sara, "From now on answer in English")

    assert await memory.get_memories(session, sara.id) == {"language": "Always answer in English"}
    await session.flush()
    saved = (
        await session.execute(select(AuditLog).where(AuditLog.action == "memory.saved"))
    ).scalar_one()
    assert saved.details == {"category": "language"}  # the value itself is not logged
    usage = (await session.execute(select(UsageLog))).scalars().all()
    assert len(usage) == 2  # one for the extractor, one for the answer
    assert (30, 5) in [(u.input_tokens, u.output_tokens) for u in usage]
    core.build_agent.cache_clear()


async def test_saved_preferences_reach_the_model(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    await memory.set_memory(session, sara.id, "answer_style", "Keep it short")
    instructions = []

    from pydantic_ai.models.function import FunctionModel

    def respond(messages, info):
        assert isinstance(messages[0], ModelRequest)
        instructions.append(messages[0].instructions or "")
        return text_reply("ok")

    use_model(monkeypatch, FunctionModel(respond))
    await handle_message(session, sara, "hello")
    assert "Keep it short" in instructions[0]
    core.build_agent.cache_clear()


async def test_a_tool_call_written_as_text_is_retried_once(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    bad = text_reply('{"name": "find_customer", "arguments": {"query": "x"}}')
    use_model(monkeypatch, scripted_model(bad, text_reply("Real answer")))
    assert await handle_message(session, sara, "show my clients") == "Real answer"
    assert await stored_messages(session) == [
        ("user", "show my clients"),
        ("assistant", "Real answer"),
    ]
    core.build_agent.cache_clear()


async def test_two_bad_answers_in_a_row_give_the_failure_message(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    bad = text_reply('{"name": "find_customer", "arguments": {}}')
    use_model(monkeypatch, scripted_model(bad, bad))
    assert await handle_message(session, sara, "show my clients") == FAILED
    assert await stored_messages(session) == []  # nothing from a failed run is kept
    core.build_agent.cache_clear()


async def test_a_model_error_is_retried_then_reported(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    from pydantic_ai.models.function import FunctionModel

    calls = []

    def explode(messages, info):
        calls.append(1)
        raise RuntimeError("429 too many tokens")

    use_model(monkeypatch, FunctionModel(explode))
    assert await handle_message(session, sara, "Hi") == FAILED
    assert len(calls) == 2
    core.build_agent.cache_clear()


async def test_a_model_error_on_the_first_try_can_recover(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    from pydantic_ai.models.function import FunctionModel

    calls = []

    def flaky(messages, info):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("temporary")
        return text_reply("Recovered")

    use_model(monkeypatch, FunctionModel(flaky))
    assert await handle_message(session, sara, "Hi") == "Recovered"
    core.build_agent.cache_clear()


async def test_unexpected_errors_never_reach_the_user(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    use_model(monkeypatch, scripted_model(text_reply("x")))

    async def broken_history(*args, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr(runner.chat, "load_history", broken_history)
    assert await handle_message(session, sara, "Hi") == FAILED
    core.build_agent.cache_clear()


async def test_the_limiter_is_per_user(session, monkeypatch):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    use_model(monkeypatch, scripted_model(text_reply("ok")))
    while message_limiter.allow(str(sara.id)):
        pass
    assert await handle_message(session, sara, "hi") == TOO_FAST
    assert await handle_message(session, omar, "hi") == "ok"
    core.build_agent.cache_clear()
