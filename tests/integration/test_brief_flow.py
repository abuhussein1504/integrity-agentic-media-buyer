"""The brief skill: load the skill, read the client, read saved findings, answer."""

from sqlalchemy import select

from app.agent import core, runner
from app.db.models import AuditLog
from app.db.repositories import research as research_repo
from tests.factories import make_customer, make_tenant, make_user
from tests.helpers import scripted_model, text_reply, tool_call


async def test_brief_uses_the_skill_and_only_saved_data(session, monkeypatch):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await research_repo.add_finding(
        session, sara, "Nile Foods: news", "Opened a factory", "https://a.com/1", "News", customer.id
    )

    async def no_preferences(text, allowed, current):
        return [], 0, 0

    model = scripted_model(
        tool_call("load_skill", name="client-brief"),
        tool_call("find_customer", query="Nile Foods"),
        tool_call("get_customer", customer_id=str(customer.id)),
        tool_call("recent_findings", client="Nile Foods", days=30),
        text_reply("Brief: Nile Foods opened a factory (https://a.com/1)."),
    )
    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: model)
    monkeypatch.setattr(runner, "extract_preferences", no_preferences)

    answer = await runner.handle_message(session, sara, "Give me a brief about Nile Foods")
    core.build_agent.cache_clear()

    assert answer.startswith("Brief:")
    await session.flush()
    actions = [r.action for r in (await session.execute(select(AuditLog))).scalars()]
    for expected in ("tool.load_skill", "tool.find_customer", "tool.get_customer", "tool.recent_findings"):
        assert expected in actions
    assert not any(a in actions for a in ("tool.search_web", "tool.read_webpage", "tool.research_client"))
