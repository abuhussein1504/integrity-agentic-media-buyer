"""Saved preferences belong to one user and must never appear in another user's prompt."""

from pydantic_ai.messages import ModelRequest
from pydantic_ai.models.function import FunctionModel

from app.agent import core, runner
from app.db.repositories import memory
from app.memory.preferences import PreferenceUpdate
from tests.factories import make_tenant, make_user
from tests.helpers import text_reply


async def test_one_users_preferences_never_reach_another_users_prompt(session, monkeypatch):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant, name="Sara"), await make_user(session, tenant, name="Omar")
    await memory.set_memory(session, sara.id, "answer_style", "SARA-ONLY-SECRET-STYLE")

    prompts: dict[str, str] = {}

    def respond(messages, info):
        assert isinstance(messages[0], ModelRequest)
        prompts[current] = messages[0].instructions or ""
        return text_reply("ok")

    async def no_preferences(text, allowed, saved):
        return [], 0, 0

    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: FunctionModel(respond))
    monkeypatch.setattr(runner, "extract_preferences", no_preferences)

    current = "sara"
    await runner.handle_message(session, sara, "hello")
    current = "omar"
    await runner.handle_message(session, omar, "hello")
    core.build_agent.cache_clear()

    assert "SARA-ONLY-SECRET-STYLE" in prompts["sara"]
    assert "SARA-ONLY-SECRET-STYLE" not in prompts["omar"]
    assert "no saved preferences yet" in prompts["omar"]


async def test_the_extractor_only_gets_the_callers_saved_values(session, monkeypatch):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    await memory.set_memory(session, sara.id, "language", "English")
    seen = {}

    async def spy(text, allowed, saved):
        seen["saved"] = dict(saved)
        return [], 0, 0

    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: FunctionModel(lambda m, i: text_reply("ok")))
    monkeypatch.setattr(runner, "extract_preferences", spy)
    await runner.handle_message(session, omar, "hello")
    core.build_agent.cache_clear()
    assert seen["saved"] == {}


async def test_a_new_preference_is_saved_for_the_speaker_only(session, monkeypatch):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)

    async def says_short(text, allowed, saved):
        return [PreferenceUpdate(category="answer_style", value="Keep answers short")], 1, 1

    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: FunctionModel(lambda m, i: text_reply("ok")))
    monkeypatch.setattr(runner, "extract_preferences", says_short)
    await runner.handle_message(session, sara, "keep it short")
    core.build_agent.cache_clear()

    assert await memory.get_memories(session, sara.id) == {"answer_style": "Keep answers short"}
    assert await memory.get_memories(session, omar.id) == {}
