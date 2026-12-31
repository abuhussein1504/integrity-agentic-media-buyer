"""Fixes found in the first real Telegram test (2026-12-23)."""

from dataclasses import dataclass

from sqlalchemy import select

from app.agent import core, runner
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
    use_model,
)

# ---- a client narrows a report only when the user names it in THIS message ------------------


@dataclass(frozen=True)
class _FakeDeps:
    user_text: str


def deps_saying(text: str) -> _FakeDeps:
    return _FakeDeps(user_text=text)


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
    assert len(clients) == 6 and out["count"] == 12  # 6 clients, 2 each
    assert out["more_waiting"] == 64 - 12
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
    assert text.count("\n- ") == 10 and text.endswith("seen before.")  # 5 each exist
    assert "3 more updates are waiting" in format_report(compact(rows), 3)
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


# ---- second Telegram test (2026-12-24) -----------------------------------------------------


async def test_word_is_only_used_when_the_current_message_asks_for_it(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    said = make_ctx(session, sara, user_text="report in 2 minutes as a word file")
    assert (await sched_tools.create_schedule(said, in_minutes=2, as_word=True))["format"] == (
        "Word file"
    )
    silent = make_ctx(session, sara, user_text="report about php in 3 minutes")
    made = await sched_tools.create_schedule(silent, in_minutes=3, as_word=True)  # from history
    assert made["format"] == "message"
    row = await session.get(Schedule, __import__("uuid").UUID(made["schedule_id"]))
    assert "as_word" not in (row.params or {})


async def test_one_client_with_news_gets_all_of_it_in_one_report(session):
    sara = await seed(session, per_client=8, clients=1)
    out = await rf_tool.recent_findings(
        make_ctx(session, sara, user_text="give me a report"), days=7, only_new=True
    )
    assert out["count"] == 8 and out["more_waiting"] == 0


async def test_nothing_new_makes_no_model_call(session, monkeypatch):
    from app.jobs import daily_report
    from tests.integration.test_scheduled_report import report_setup

    user, _, _web, schedule = await report_setup(session, monkeypatch, links={})
    use_model(monkeypatch, text_reply("The model was called."))
    result = await daily_report.build_daily_report(session, user, schedule)
    assert result.text == NOTHING_NEW  # not the model's text and result.finding_ids == []


def test_split_text_cuts_between_client_blocks():
    from app.bot.formatting import split_text

    block = "Name:\n" + "- line\n" * 20
    text = "\n\n".join(block.strip() for _ in range(6))
    chunks = split_text(text, limit=len(block) * 2 + 20)
    assert all(chunk.startswith("Name:") for chunk in chunks)


def test_markdown_links_are_removed_from_the_about_text():
    from app.tools.research_client import _about

    source = {
        "kind": "client_website_page",
        "title": "Python.org",
        "_excerpt": "Welcome to [Python.org](https://python.org/). Get started.",
    }
    about = _about([source])
    assert about is not None
    assert "](" not in about and "Welcome to Python.org" in about


# ---- round 3: client names known, exact confirmation, research that resumes ----------------


async def test_the_schedule_confirmation_replaces_whatever_the_model_writes(session, monkeypatch):
    from tests.helpers import tool_call

    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "PHP", assigned_to=[sara])
    core.build_agent.cache_clear()
    monkeypatch.setattr(runner, "extract_preferences", _no_preferences)
    monkeypatch.setattr(
        core,
        "build_model",
        lambda: scripted_model(
            tool_call("create_schedule", job_type="one_time_report", in_minutes=2, clients=["PHP"]),
            text_reply("Here is your report: PHP news ... (written by the model)"),
        ),
    )
    answer = await runner.handle_message(session, sara, "give me a report about php in 2 minutes")
    assert answer.startswith("Done. Your one-time report for PHP will be sent as a message at ")
    assert "model" not in answer
    contents = [m.content for m in (await session.execute(select(Message))).scalars()]
    assert answer in contents


def test_confirmation_text_for_each_kind_of_schedule():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("Asia/Riyadh")
    at = datetime(2030, 1, 5, 9, 30, tzinfo=zone)
    daily = sched_tools._confirmation(True, DAILY, at, "Asia/Riyadh", {}, True)
    assert daily == (
        "Done. Your daily report for all your clients will be sent as a Word file "
        "every day at 09:30 (Asia/Riyadh)."
    )
    once = sched_tools._confirmation(
        False, sched_tools.ONCE, at, "Asia/Riyadh", {"client_names": ["A", "B"]}, False
    )
    assert once.startswith("You already have this one. Your one-time report for A, B")
    assert "on 2030-01-05 at 09:30" in once


async def test_the_agent_knows_the_names_of_the_users_clients(session, monkeypatch):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "PHP", assigned_to=[sara])
    await make_customer(session, tenant, "Laravel", assigned_to=[sara])
    seen = []
    core.build_agent.cache_clear()
    monkeypatch.setattr(runner, "extract_preferences", _no_preferences)

    from pydantic_ai.models.function import FunctionModel

    def respond(messages, info):
        parts = [str(getattr(p, "content", "")) for m in messages for p in m.parts]
        parts += [str(getattr(m, "instructions", "") or "") for m in messages]
        seen.append(" ".join(parts))
        return text_reply("ok")

    monkeypatch.setattr(core, "build_model", lambda: FunctionModel(respond))
    await runner.handle_message(session, sara, "report about php")
    joined = " ".join(seen)
    assert "PHP" in joined and "Laravel" in joined
    assert "in public" in joined


def test_plain_removes_markdown_links():
    from app.tools.report_text import plain

    assert plain("See [the docs](https://php.net/x) now") == "See the docs now"
    assert "http" not in plain("[a](https://a.b) and [c](https://c.d)")
