from types import SimpleNamespace
from typing import cast

from sqlalchemy import select

from app.agent import core, runner
from app.agent.deps import AgentDeps
from app.db.models import Message, Schedule
from app.db.repositories import research as research_repo
from app.jobs import runner as job_runner
from app.jobs.timing import DAILY
from app.tools import recent_findings as rf_tool
from app.tools import schedules as sched_tools
from app.tools.named import client_named
from app.tools.report_text import NOTHING_NEW, compact, format_report, shorten
from tests.factories import make_ctx, make_customer, make_tenant, make_user
from tests.helpers import scripted_model, text_reply
from tests.integration.test_scheduled_report import (
    NOW,
    Sent,
    person,
    schedule_for,
    session_factory,
)

# ---- a client narrows a report only when the user names it in THIS message ------------------


def deps_saying(text: str) -> AgentDeps:
    return cast(AgentDeps, SimpleNamespace(user_text=text))


def test_client_named_looks_at_the_current_message_only():
    assert client_named(deps_saying(""), "PHP")  # a job: names come from the schedule
    assert client_named(deps_saying("report about php and python"), "PHP")
    assert client_named(deps_saying("report about php and python"), "x", "Python Test Client")
    assert not client_named(deps_saying("give me a report in 2 minutes"), "PHP", "PHP")
    # words like "test" or "client" must not match every test client
    assert not client_named(deps_saying("my test clients report"), "Python Test Client")


async def test_a_schedule_ignores_clients_the_user_did_not_name_now(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    for name in ("PHP", "Python Test Client"):
        await make_customer(session, tenant, name, assigned_to=[sara])
    ctx = make_ctx(session, sara, user_text="give me a report in 2 minutes")
    made = await sched_tools.create_schedule(
        ctx, job_type="one_time_report", in_minutes=2, clients=["PHP", "Python Test Client"]
    )
    assert made["client"] == "all clients"
    row = await session.get(Schedule, __import__("uuid").UUID(made["schedule_id"]))
    assert "client_ids" not in (row.params or {})

    named = make_ctx(session, sara, user_text="report about php in 3 minutes")
    made = await sched_tools.create_schedule(
        named, job_type="one_time_report", in_minutes=3, clients=["PHP", "Python Test Client"]
    )
    assert made["client"] == "PHP"


async def test_in_minutes_with_the_daily_type_becomes_a_one_time_report(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    made = await sched_tools.create_schedule(
        make_ctx(session, sara), job_type="daily_report", in_minutes=2, as_word=True
    )
    assert made["job_type"] == "one_time_report" and made["format"] == "Word file"
    assert "error" not in made


# ---- the model request stays small ---------------------------------------------------------


async def seed(session, per_client=8, clients=8):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    for c in range(clients):
        customer = await make_customer(session, tenant, f"Client {c:02d}", assigned_to=[sara])
        for n in range(per_client):
            await research_repo.add_finding(
                session,
                sara,
                f"Client {c:02d}: topic {n}",
                "word " * 200,
                f"https://x.example/{c}/{n}",
                "t",
                customer.id,
            )
    return sara


async def test_recent_findings_gives_a_few_short_findings_per_client(session):
    sara = await seed(session)
    ctx = make_ctx(session, sara, user_text="give me a report")
    out = await rf_tool.recent_findings(ctx, days=7, only_new=True)
    clients = {f["client"] for f in out["findings"]}
    assert len(clients) == 6 and out["count"] == 18  # 6 clients, 3 each
    assert all(len(f["summary"]) <= 210 for f in out["findings"])
    # only what was returned is marked as shown: the rest comes in the next report
    again = await rf_tool.recent_findings(ctx, days=7, only_new=True)
    assert again["count"] > 0
    assert not {f["source_url"] for f in out["findings"]} & {
        f["source_url"] for f in again["findings"]
    }


async def test_recent_findings_ignores_a_client_the_user_did_not_name(session):
    sara = await seed(session, per_client=1, clients=3)
    out = await rf_tool.recent_findings(
        make_ctx(session, sara, user_text="give me a report"), client="Client 01"
    )
    assert {f["client"] for f in out["findings"]} == {"Client 00", "Client 01", "Client 02"}
    out = await rf_tool.recent_findings(
        make_ctx(session, sara, user_text="what is new for client 01?"), client="Client 01"
    )
    assert {f["client"] for f in out["findings"]} == {"Client 01"}


async def test_the_plain_report_text_is_built_by_code(session):
    sara = await seed(session, per_client=5, clients=2)
    rows = await research_repo.recent_findings(session, sara, None, 7, limit=80)
    text = format_report(compact(rows))
    assert text.startswith("Client 00:\n- topic") and "\n\nClient 01:\n" in text
    assert text.count("\n- ") == 6 and text.endswith("seen before.")
    assert format_report([]) == NOTHING_NEW
    assert shorten("a " * 300, 20).endswith("...") and len(shorten("a " * 300, 20)) <= 24


# ---- jobs --------------------------------------------------------------------------------


async def test_the_second_attempt_of_a_job_works_after_the_first_one_failed(session):
    user = await person(session)
    await schedule_for(session, user)
    calls = []

    async def handler(session, user, schedule):
        calls.append(schedule.kind)  # reading the row failed after a rollback (MissingGreenlet)
        if len(calls) == 1:
            raise RuntimeError("model too busy")
        return "Nile Foods:\n- ok"

    sent = Sent()
    [outcome] = await job_runner.run_due_schedules(
        session_factory(session), NOW, sent, {DAILY: handler}
    )
    assert outcome.status == "done" and calls == [DAILY, DAILY]
    assert sent.messages and "ok" in sent.messages[0][1]


# ---- the user never sees tool or field names -----------------------------------------------


async def _no_preferences(text, allowed, current):
    return [], 0, 0


async def test_an_answer_with_internal_names_is_replaced_and_not_kept_in_the_chat(
    session, monkeypatch
):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    core.build_agent.cache_clear()
    monkeypatch.setattr(runner, "extract_preferences", _no_preferences)
    monkeypatch.setattr(
        core,
        "build_model",
        lambda: scripted_model(
            text_reply(
                'I can\'t schedule that. Use the "in_minutes" field for job_type one_time_report.'
            )
        ),
    )
    answer = await runner.handle_message(session, sara, "report in 2 minutes")
    assert answer == runner.LEAKED
    contents = [m.content for m in (await session.execute(select(Message))).scalars()]
    assert contents == ["report in 2 minutes", runner.LEAKED]


def test_leak_check_catches_field_names_only():
    assert runner.leaks_internals("set in_minutes to 2")
    assert not runner.leaks_internals("Your daily report will arrive in 2 minutes.")
