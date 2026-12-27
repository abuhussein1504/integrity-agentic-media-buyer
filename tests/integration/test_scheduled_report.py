import logging
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.methods import SendMessage
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent import core, runner
from app.bot import formatting
from app.db.models import (
    AuditLog,
    Customer,
    JobRun,
    Message,
    ResearchFinding,
    Schedule,
    Tenant,
    User,
    UserIdentity,
)
from app.db.repositories import memory
from app.db.repositories import research as research_repo
from app.db.repositories import schedules as repo
from app.integrations.search_provider import SearchResult
from app.jobs import daily_report, scheduler
from app.jobs import runner as job_runner
from app.security.identity import CurrentUser
from app.security.rate_limit import web_limiter
from tests.factories import make_customer, make_tenant, make_user
from tests.helpers import scripted_model, text_reply, tool_call
from tests.integration.test_research_flow import LINKS, FakeWeb

NOW = datetime(2026, 12, 12, 7, 5, tzinfo=UTC)  # 09:05 in Cairo
REPORT = "Daily report: Nile Foods opened a factory."


class Factory:
    """A session factory that hands out the test session and never closes it."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def __call__(self) -> AbstractAsyncContextManager[AsyncSession]:
        @asynccontextmanager
        async def open_session() -> AsyncIterator[AsyncSession]:
            yield self.session

        return open_session()


def session_factory(session: AsyncSession) -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], Factory(session))


class Sent:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []

    async def __call__(self, chat_id: int, text: str) -> None:
        self.messages.append((chat_id, text))


def use_model(monkeypatch: pytest.MonkeyPatch, *responses: ModelResponse) -> None:
    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: scripted_model(*responses))


async def person(
    session: AsyncSession,
    tenant: Tenant | None = None,
    role: str = "account_manager",
    telegram: int | None = 111,
    active: bool = True,
) -> CurrentUser:
    tenant = tenant or await make_tenant(session)
    user = await make_user(session, tenant, role=role, active=active)
    if telegram is not None:
        session.add(UserIdentity(user_id=user.id, provider="telegram", external_id=str(telegram)))
        await session.flush()
    return user


async def schedule_for(
    session: AsyncSession,
    user: CurrentUser,
    run_time: str = "09:00",
    tz: str = "Africa/Cairo",
    created: datetime | None = None,
    kind: str = "daily_report",
    params: dict[str, Any] | None = None,
) -> Schedule:
    schedule, _ = await repo.create_schedule(session, user, kind, run_time, tz, {})
    schedule.params = {
        "not_before": (created or NOW - timedelta(days=1)).isoformat(),
        **(params or {}),
    }
    await session.flush()
    return schedule


async def runs(session: AsyncSession) -> list[JobRun]:
    return list((await session.execute(select(JobRun))).scalars())


async def ok_handler(session, user, schedule):
    return "report text"


async def run(
    session: AsyncSession,
    sent: job_runner.Sender,
    handlers: dict[str, job_runner.Handler] | None = None,
    now: datetime = NOW,
) -> list[job_runner.RunOutcome]:
    return await job_runner.run_due_schedules(session_factory(session), now, sent, handlers)


# ---- runner rules ---------------------------------------------------------------------


async def test_due_schedule_runs_once_and_sends_to_the_owner(session):
    user = await person(session, telegram=555)
    await schedule_for(session, user)
    sent = Sent()
    outcomes = await run(session, sent, {"daily_report": ok_handler})
    assert [o.status for o in outcomes] == ["done"]
    assert sent.messages == [(555, "report text")]
    assert [r.status for r in await runs(session)] == ["done"]

    # one minute later the same day: nothing runs again
    again = await run(session, sent, {"daily_report": ok_handler}, NOW + timedelta(minutes=1))
    assert [o.status for o in again] == ["skipped"]
    assert len(sent.messages) == 1


async def test_not_due_and_inactive_schedules_do_nothing(session):
    user = await person(session)
    schedule = await schedule_for(session, user)
    sent = Sent()
    assert await run(session, sent, {"daily_report": ok_handler}, NOW - timedelta(hours=3)) == []
    schedule.is_active = False
    await session.flush()
    assert await run(session, sent, {"daily_report": ok_handler}) == []
    assert sent.messages == []


async def test_new_schedule_does_not_fire_for_a_time_that_already_passed(session):
    user = await person(session)
    schedule, _ = await repo.create_schedule(
        session, user, "daily_report", "09:00", "Africa/Cairo", {}
    )
    schedule.params = {"not_before": datetime(2026, 12, 12, 7, 2, tzinfo=UTC).isoformat()}
    await session.flush()
    assert await run(session, Sent(), {"daily_report": ok_handler}) == []


async def test_the_claim_is_final_even_when_the_job_crashes_halfway(session):
    user = await person(session)
    await schedule_for(session, user)
    sent = Sent()

    async def crash(session, user, schedule):
        raise RuntimeError("x" * 500)

    await run(session, sent, {"daily_report": crash})
    again = await run(session, sent, {"daily_report": ok_handler}, NOW + timedelta(minutes=1))
    assert [o.status for o in again] == ["skipped"]
    only = (await runs(session))[0]
    assert only.status == "failed"
    assert (
        only.error is not None
        and only.error.startswith("RuntimeError: xxx")
        and len(only.error) < 330
    )


async def test_failure_is_retried_then_recorded_and_the_owner_is_told(session):
    user = await person(session, telegram=777)
    await schedule_for(session, user)
    sent = Sent()
    calls: list[int] = []

    async def always_fails(session, user, schedule):
        calls.append(1)
        raise ValueError("model is down")

    outcomes = await run(session, sent, {"daily_report": always_fails})
    assert len(calls) == 2  # job_attempts
    assert (
        outcomes[0].status == "failed"
        and outcomes[0].error is not None
        and "model is down" in outcomes[0].error
    )
    assert len(sent.messages) == 1 and sent.messages[0][0] == 777
    assert "could not prepare your daily report" in sent.messages[0][1]
    assert "model is down" not in sent.messages[0][1]  # no technical details for the user


async def test_second_attempt_can_succeed(session):
    user = await person(session)
    await schedule_for(session, user)
    sent = Sent()
    calls: list[int] = []

    async def flaky(session, user, schedule):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("temporary")
        return "second time"

    outcomes = await run(session, sent, {"daily_report": flaky})
    assert outcomes[0].status == "done" and sent.messages[0][1] == "second time"
    assert (await runs(session))[0].error is None


async def test_send_failure_is_recorded_and_the_job_is_not_run_again(session):
    user = await person(session)
    await schedule_for(session, user)
    calls: list[str] = []

    async def send(chat_id, text):
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("telegram is down")

    outcomes = await job_runner.run_due_schedules(
        session_factory(session), NOW, send, {"daily_report": ok_handler}
    )
    assert (
        outcomes[0].status == "failed"
        and outcomes[0].error is not None
        and "telegram is down" in outcomes[0].error
    )
    assert len(calls) == 2  # the report, then the failure notice
    again = await run(session, Sent(), {"daily_report": ok_handler}, NOW + timedelta(minutes=1))
    assert [o.status for o in again] == ["skipped"]


async def test_failure_notice_that_cannot_be_sent_does_not_crash(session, caplog):
    user = await person(session)
    await schedule_for(session, user)

    async def dead_send(chat_id, text):
        raise RuntimeError("no network")

    async def fails(session, user, schedule):
        raise ValueError("boom")

    with caplog.at_level(logging.ERROR):
        outcomes = await job_runner.run_due_schedules(
            session_factory(session), NOW, dead_send, {"daily_report": fails}
        )
    assert outcomes[0].status == "failed"
    assert "could not tell the owner" in caplog.text


async def test_inactive_owner_stops_the_schedule(session):
    user = await person(session, active=False)
    schedule = await schedule_for(session, user)
    sent = Sent()
    outcomes = await run(session, sent, {"daily_report": ok_handler})
    assert (
        outcomes[0].status == "failed"
        and outcomes[0].error is not None
        and "not active" in outcomes[0].error
    )
    await session.refresh(schedule)
    assert not schedule.is_active
    assert sent.messages == []


async def test_owner_without_telegram_fails_quietly(session):
    user = await person(session, telegram=None)
    await schedule_for(session, user)
    sent = Sent()
    outcomes = await run(session, sent, {"daily_report": ok_handler})
    assert (
        outcomes[0].status == "failed"
        and outcomes[0].error is not None
        and "Telegram" in outcomes[0].error
    )
    assert sent.messages == []


async def test_unknown_job_type_fails_with_a_notice(session):
    user = await person(session)
    await schedule_for(session, user, kind="mystery")
    sent = Sent()
    outcomes = await run(session, sent, {"daily_report": ok_handler})
    assert (
        outcomes[0].status == "failed"
        and outcomes[0].error is not None
        and "unknown job type" in outcomes[0].error
    )
    assert "mystery" in sent.messages[0][1].replace("_", " ") or "report" in sent.messages[0][1]


async def test_schedule_deleted_after_it_was_found_fails(session, monkeypatch):
    user = await person(session)
    schedule = await schedule_for(session, user)
    real_get = type(session).get

    async def get_none(self, model, key, *a, **k):
        return None if model is Schedule else await real_get(self, model, key, *a, **k)

    monkeypatch.setattr(type(session), "get", get_none)
    outcomes = await run(session, Sent(), {"daily_report": ok_handler})
    assert (
        outcomes[0].status == "failed"
        and outcomes[0].error is not None
        and "no longer exists" in outcomes[0].error
    )
    monkeypatch.undo()
    assert schedule.id


async def test_old_running_rows_are_marked_failed_on_the_next_tick(session):
    user = await person(session)
    schedule = await schedule_for(session, user)
    run_id = await repo.claim_run(session, schedule.id, "2026-12-11")
    await session.flush()
    stale = (await runs(session))[0]
    stale.created_at = NOW - timedelta(hours=2)
    await session.flush()
    await run(session, Sent(), {"daily_report": ok_handler})
    await session.refresh(stale)
    assert stale.id == run_id and stale.status == "failed"


async def test_one_bad_job_does_not_block_the_others(session, monkeypatch):
    first = await person(session, telegram=1)
    second = await person(session, telegram=2)
    await schedule_for(session, first)
    await schedule_for(session, second)
    sent = Sent()

    async def fails_for_first(session, user, schedule):
        if user.id == first.id:
            raise ValueError("bad")
        return "fine"

    outcomes = await run(session, sent, {"daily_report": fails_for_first})
    assert sorted(o.status for o in outcomes) == ["done", "failed"]
    assert (2, "fine") in sent.messages


async def test_a_crash_outside_the_job_is_logged_and_the_loop_continues(
    session, monkeypatch, caplog
):
    first = await person(session, telegram=1)
    second = await person(session, telegram=2)
    await schedule_for(session, first)
    await schedule_for(session, second)
    real = job_runner._run_one
    seen: list[Any] = []

    async def flaky_run_one(factory, schedule_id, period, send, handlers, send_file=None):
        seen.append(schedule_id)
        if len(seen) == 1:
            raise RuntimeError("db hiccup")
        return await real(factory, schedule_id, period, send, handlers, send_file)

    monkeypatch.setattr(job_runner, "_run_one", flaky_run_one)
    with caplog.at_level(logging.ERROR):
        outcomes = await run(session, Sent(), {"daily_report": ok_handler})
    assert len(outcomes) == 1 and "crashed" in caplog.text


async def test_default_handlers_are_used_when_none_given(session):
    assert job_runner.HANDLERS["daily_report"] is daily_report.build_daily_report
    assert await job_runner.run_due_schedules(session_factory(session), NOW, Sent()) == []


async def test_job_uses_the_owners_current_role(session):
    user = await person(session, role="admin")
    await schedule_for(session, user)
    seen: list[tuple[str, bool]] = []

    async def spy(session, owner, schedule):
        seen.append((owner.role, owner.all_customers))
        return "ok"

    row = (await session.execute(select(User).where(User.id == user.id))).scalar_one()
    row.role = "account_manager"  # demoted after creating the schedule
    await session.flush()
    await run(session, Sent(), {"daily_report": spy})
    assert seen == [("account_manager", False)]


# ---- the daily report job -------------------------------------------------------------


async def report_setup(
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    names: tuple[str, ...] = ("Nile Foods",),
    links: dict[str, Any] = LINKS,
    results: dict[tuple[str, ...] | None, list[SearchResult]] | None = None,
) -> tuple[CurrentUser, list[Customer], FakeWeb, Schedule]:
    tenant = await make_tenant(session)
    user = await person(session, tenant)
    customers = [
        await make_customer(session, tenant, name, web_links=links, assigned_to=[user])
        for name in names
    ]
    web = FakeWeb(monkeypatch, results=results or {})
    schedule = await schedule_for(session, user)
    return user, customers, web, schedule


async def test_daily_report_refreshes_research_then_answers_and_keeps_the_chat(
    session, monkeypatch
):
    results: dict[tuple[str, ...] | None, list[SearchResult]] = {
        ("nile.example",): [SearchResult("News", "https://nile.example/news", "New factory")],
    }
    user, [customer], web, schedule = await report_setup(session, monkeypatch, results=results)
    await memory.set_memory(session, user.id, "work_focus", "new product launches")
    use_model(monkeypatch, text_reply(REPORT))

    text = await daily_report.build_daily_report(session, user, schedule)

    assert text.text == REPORT
    assert web.fetched  # the website was read by code, not by the model
    assert any("new product launches" in s["query"] for s in web.searches)
    findings = list((await session.execute(select(ResearchFinding))).scalars())
    assert findings and all(
        f.customer_id == customer.id and f.created_by_user_id == user.id for f in findings
    )
    contents = [m.content for m in (await session.execute(select(Message))).scalars()]
    assert "Send me my report." in contents and REPORT in contents
    assert daily_report.PROMPT not in contents  # the job prompt is not kept in the chat
    actions = {a.action: a for a in (await session.execute(select(AuditLog))).scalars()}
    assert actions["job.daily_report"].target_id == str(schedule.id)
    assert actions["job.daily_report"].details == {"clients_researched": 1, "kind": "daily_report"}
    assert actions["job.daily_report"].target_type == "schedule"


async def test_only_clients_with_links_are_researched_and_the_number_is_capped(
    session, monkeypatch
):
    tenant = await make_tenant(session)
    user = await person(session, tenant)
    for index in range(5):
        await make_customer(session, tenant, f"Linked {index}", web_links=LINKS, assigned_to=[user])
    await make_customer(session, tenant, "No links", web_links={}, assigned_to=[user])
    await make_customer(
        session, tenant, "Empty links", web_links={"website": ""}, assigned_to=[user]
    )
    web = FakeWeb(monkeypatch)
    schedule = await schedule_for(session, user)
    use_model(monkeypatch, text_reply(REPORT))
    await daily_report.build_daily_report(session, user, schedule)
    assert len(web.fetched) == 3  # daily_report_max_clients


async def test_clients_the_owner_cannot_see_are_never_researched(session, monkeypatch):
    tenant = await make_tenant(session)
    user = await person(session, tenant)
    await make_customer(session, tenant, "Not mine", web_links=LINKS, assigned_to=[])
    web = FakeWeb(monkeypatch)
    schedule = await schedule_for(session, user)
    use_model(monkeypatch, text_reply(REPORT))
    await daily_report.build_daily_report(session, user, schedule)
    assert web.fetched == [] and web.searches == []


async def seed_finding(session, user, customer):
    await research_repo.add_finding(
        session, user, "News", "Opened a factory", "https://nile.example/n", "News", customer.id
    )


async def test_a_failing_client_research_does_not_stop_the_report(session, monkeypatch, caplog):
    user, [customer], _web, schedule = await report_setup(session, monkeypatch)
    await seed_finding(session, user, customer)

    async def broken(deps, customer, focus=None):
        raise RuntimeError("search is down")

    monkeypatch.setattr(daily_report, "research_customer", broken)
    use_model(monkeypatch, text_reply(REPORT))
    with caplog.at_level(logging.ERROR):
        assert (await daily_report.build_daily_report(session, user, schedule)).text == REPORT
    assert "research failed" in caplog.text


async def test_hourly_web_limit_ends_research_but_still_makes_the_report(session, monkeypatch):
    user, customers, web, schedule = await report_setup(session, monkeypatch, names=("A", "B"))
    await seed_finding(session, user, customers[0])
    for _ in range(1000):
        web_limiter.allow(str(user.id))  # use up the user's web budget
    use_model(monkeypatch, text_reply(REPORT))
    assert (await daily_report.build_daily_report(session, user, schedule)).text == REPORT
    assert web.fetched == []
    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "job.daily_report"))
    ).scalar_one()
    assert audit.details == {"clients_researched": 0, "kind": "daily_report"}


async def test_report_audit_row_is_not_tagged_with_the_last_client(session, monkeypatch):
    user, _, _web, schedule = await report_setup(session, monkeypatch)
    use_model(monkeypatch, text_reply(REPORT))
    await daily_report.build_daily_report(session, user, schedule)
    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "job.daily_report"))
    ).scalar_one()
    assert audit.target_type == "schedule"


async def test_web_search_by_the_agent_after_research_is_not_tagged_with_a_client(
    session, monkeypatch
):
    from app.tools import web_search

    user, _, _web, schedule = await report_setup(session, monkeypatch)
    monkeypatch.setattr(
        web_search,
        "search",
        lambda *a, **k: _async_value([SearchResult("T", "https://x.com/1", "s")]),
    )
    use_model(monkeypatch, tool_call("search_web", query="egypt retail"), text_reply(REPORT))
    await daily_report.build_daily_report(session, user, schedule)
    row = (
        await session.execute(select(AuditLog).where(AuditLog.action == "tool.search_web"))
    ).scalar_one()
    assert row.target_type is None and row.target_id is None


async def _async_value(value):
    return value


async def test_agent_failure_sends_the_plain_report_written_by_code(session, monkeypatch):
    user, _, _web, schedule = await report_setup(session, monkeypatch)
    use_model(monkeypatch)  # a model with no answers: every run fails
    result = await daily_report.build_daily_report(session, user, schedule)
    assert "Nile Foods:" in result.text and result.text.endswith("seen before.")
    assert result.finding_ids  # only these are marked as shown


async def test_full_run_through_the_scheduler_sends_the_report_in_telegram(session, monkeypatch):
    _user, _, _web, _schedule = await report_setup(session, monkeypatch)
    use_model(monkeypatch, text_reply(REPORT))
    sent = Sent()
    outcomes = await run(session, sent)
    assert [o.status for o in outcomes] == ["done"]
    assert sent.messages == [(111, REPORT)]
    assert (await runs(session))[0].status == "done"


async def test_run_prompt_returns_none_when_the_model_keeps_failing(session, monkeypatch):
    user = await person(session)
    from tests.factories import make_deps

    deps = make_deps(session, user)
    use_model(
        monkeypatch,
        text_reply('{"name": "x", "arguments": {}}'),
        text_reply('{"name": "x", "arguments": {}}'),
    )
    assert await runner.run_prompt(session, user, "hi", deps) is None


# ---- one-time reports, reports about one client -----------------------------------------


def once_params(minutes_from_now: float = 0, **extra):
    return {"run_at": (NOW + timedelta(minutes=minutes_from_now)).isoformat(), **extra}


async def once_for(
    session: AsyncSession, user: CurrentUser, minutes_from_now: float = -1, **extra: Any
) -> Schedule:
    return await schedule_for(
        session, user, kind="one_time_report", params=once_params(minutes_from_now, **extra)
    )


async def test_one_time_report_runs_once_then_switches_itself_off(session):
    user = await person(session, telegram=9)
    schedule = await once_for(session, user)
    sent = Sent()
    outcomes = await run(session, sent, {"one_time_report": ok_handler})
    assert [o.status for o in outcomes] == ["done"] and sent.messages == [(9, "report text")]
    await session.refresh(schedule)
    assert not schedule.is_active
    assert (
        await run(session, sent, {"one_time_report": ok_handler}, NOW + timedelta(minutes=1)) == []
    )


async def test_one_time_report_that_fails_is_also_switched_off_and_the_owner_told(session):
    user = await person(session, telegram=9)
    schedule = await once_for(session, user)
    sent = Sent()

    async def fails(session, user, schedule):
        raise ValueError("bad")

    outcomes = await run(session, sent, {"one_time_report": fails})
    assert outcomes[0].status == "failed"
    assert "one time report" in sent.messages[-1][1]
    await session.refresh(schedule)
    assert not schedule.is_active


async def test_one_time_report_waits_for_its_time(session):
    user = await person(session)
    schedule = await once_for(session, user, minutes_from_now=2)
    assert await run(session, Sent(), {"one_time_report": ok_handler}) == []
    await session.refresh(schedule)
    assert schedule.is_active
    later = await run(session, Sent(), {"one_time_report": ok_handler}, NOW + timedelta(minutes=2))
    assert [o.status for o in later] == ["done"]


async def test_one_time_report_that_was_missed_is_switched_off_without_running(session):
    user = await person(session)
    schedule = await once_for(session, user, minutes_from_now=-300)  # app was off for 5 hours
    sent = Sent()
    assert await run(session, sent, {"one_time_report": ok_handler}) == []
    await session.refresh(schedule)
    assert not schedule.is_active and sent.messages == []


async def test_one_time_row_without_a_valid_time_is_switched_off(session):
    user = await person(session)
    schedule = await schedule_for(session, user, kind="one_time_report", params={"run_at": "junk"})
    assert await run(session, Sent(), {"one_time_report": ok_handler}) == []
    await session.refresh(schedule)
    assert not schedule.is_active


async def test_daily_and_one_time_schedules_of_one_user_run_independently(session):
    user = await person(session, telegram=3)
    await schedule_for(session, user)
    await once_for(session, user)
    await schedule_for(session, user, run_time="09:01")
    sent = Sent()
    outcomes = await run(session, sent, {"daily_report": ok_handler, "one_time_report": ok_handler})
    assert sorted(o.status for o in outcomes) == ["done", "done", "done"]
    assert len(sent.messages) == 3


async def test_report_about_one_client_researches_only_that_client(session, monkeypatch):
    tenant = await make_tenant(session)
    user = await person(session, tenant)
    nile = await make_customer(session, tenant, "Nile Foods", web_links=LINKS, assigned_to=[user])
    await make_customer(session, tenant, "Other Co", web_links=LINKS, assigned_to=[user])
    web = FakeWeb(monkeypatch)
    schedule = await schedule_for(session, user, params={"client_id": str(nile.id)})
    seen: list[str] = []

    def respond(messages, info):
        seen.append(str(messages))
        return text_reply(REPORT)

    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: FunctionModel(respond))
    await daily_report.build_daily_report(session, user, schedule)
    assert len(web.fetched) == 1
    findings = list((await session.execute(select(ResearchFinding))).scalars())
    assert findings and {f.customer_id for f in findings} == {nile.id}
    assert "about the client Nile Foods ONLY" in seen[0]
    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "job.daily_report"))
    ).scalar_one()
    assert audit.details["clients"] == ["Nile Foods"]


async def test_report_about_one_client_without_links_just_uses_saved_findings(session, monkeypatch):
    tenant = await make_tenant(session)
    user = await person(session, tenant)
    plain = await make_customer(session, tenant, "Plain Co", web_links={}, assigned_to=[user])
    await seed_finding(session, user, plain)
    web = FakeWeb(monkeypatch)
    schedule = await schedule_for(session, user, params={"client_id": str(plain.id)})
    use_model(monkeypatch, text_reply(REPORT))
    assert (await daily_report.build_daily_report(session, user, schedule)).text == REPORT
    assert web.fetched == []


async def test_one_time_report_prompt_does_not_say_daily(session):
    once = Schedule(kind="one_time_report", params={})
    daily = Schedule(kind="daily_report", params={})
    assert daily_report.make_prompt(once, None).startswith("Prepare my report now.")
    assert daily_report.make_prompt(daily, None) == daily_report.PROMPT
    assert "my report now, about the client X ONLY" in daily_report.make_prompt(once, ["X"])
    assert "my daily report now, about the client X ONLY" in daily_report.make_prompt(daily, ["X"])


@pytest.mark.parametrize("client_id", ["not-a-uuid", "00000000-0000-0000-0000-000000000000"])
async def test_report_fails_when_the_client_is_gone(session, monkeypatch, client_id):
    user = await person(session)
    schedule = await schedule_for(session, user, params={"client_id": client_id})
    with pytest.raises(daily_report.ReportFailed, match="no longer available"):
        await daily_report.build_daily_report(session, user, schedule)


async def test_report_fails_when_the_owner_lost_access_to_the_client(session, monkeypatch):
    tenant = await make_tenant(session)
    user = await person(session, tenant)
    nile = await make_customer(session, tenant, "Nile Foods", web_links=LINKS, assigned_to=[])
    web = FakeWeb(monkeypatch)
    schedule = await schedule_for(session, user, params={"client_id": str(nile.id)})
    use_model(monkeypatch, text_reply(REPORT))
    with pytest.raises(daily_report.ReportFailed):
        await daily_report.build_daily_report(session, user, schedule)
    assert web.fetched == [] and web.searches == []


# ---- scheduler wiring and sending -----------------------------------------------------


async def test_tick_runs_due_schedules_with_the_telegram_sender(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_run(factory, now, send, handlers=None, send_file=None):
        captured.update(factory=factory, now=now, send=send, send_file=send_file)
        return []

    monkeypatch.setattr(scheduler, "run_due_schedules", fake_run)
    bot = SimpleNamespace(send_message=AsyncMock())
    monkeypatch.setattr(formatting, "split_text", lambda text: [text])
    await scheduler.tick(cast(Bot, bot))
    assert captured["factory"] is scheduler.SessionLocal
    assert captured["now"].tzinfo is not None
    assert captured["send_file"] is not None
    await captured["send"](42, "hello")
    bot.send_message.assert_awaited()


async def test_tick_never_raises(monkeypatch, caplog):
    monkeypatch.setattr(scheduler, "run_due_schedules", AsyncMock(side_effect=RuntimeError("db")))
    with caplog.at_level(logging.ERROR):
        await scheduler.tick(cast(Bot, SimpleNamespace()))
    assert "tick failed" in caplog.text


def test_build_scheduler_has_one_safe_interval_job():
    built = scheduler.build_scheduler(cast(Bot, SimpleNamespace()))
    jobs = {job.id: job for job in built.get_jobs()}
    assert set(jobs) == {"due-schedules", "prepare-schedules"}
    for job in jobs.values():
        assert job.max_instances == 1 and job.coalesce is True
    # sending starts at the beginning of each minute, preparing half a minute later
    fields = {f.name: str(f) for f in jobs["due-schedules"].trigger.fields}
    assert fields["second"] == "2" and fields["minute"] == "*"
    assert {f.name: str(f) for f in jobs["prepare-schedules"].trigger.fields}["second"] == "30"


async def test_send_formatted_sends_html_and_falls_back_to_plain_text():
    from aiogram.exceptions import TelegramBadRequest

    bot = SimpleNamespace(send_message=AsyncMock())
    await formatting.send_formatted(cast(Bot, bot), 5, "**bold** text")
    call = bot.send_message.await_args
    assert call is not None
    assert (
        call.args[0] == 5 and "<b>bold</b>" in call.args[1] and call.kwargs["parse_mode"] == "HTML"
    )

    bot = SimpleNamespace(
        send_message=AsyncMock(
            side_effect=[
                TelegramBadRequest(
                    method=SendMessage(chat_id=5, text="text <b"), message="bad html"
                ),
                None,
            ]
        )
    )
    await formatting.send_formatted(cast(Bot, bot), 5, "text <b")
    assert bot.send_message.await_count == 2
    assert bot.send_message.await_args is not None
    assert bot.send_message.await_args.kwargs["parse_mode"] is None

    bot = SimpleNamespace(send_message=AsyncMock())
    await formatting.send_formatted(cast(Bot, bot), 5, "   ")
    bot.send_message.assert_not_awaited()


async def test_run_bot_starts_and_stops_the_scheduler(monkeypatch):
    from app.bot import telegram

    bot = SimpleNamespace(
        set_my_commands=AsyncMock(),
        delete_webhook=AsyncMock(),
        session=SimpleNamespace(close=AsyncMock()),
    )
    order: list[str] = []
    fake = SimpleNamespace(
        running=True,
        start=lambda: order.append("start"),
        shutdown=lambda wait: order.append(f"shutdown wait={wait}"),
    )
    dp = SimpleNamespace(start_polling=AsyncMock(side_effect=lambda b: order.append("polling")))
    monkeypatch.setattr(telegram, "build_bot", lambda: bot)
    monkeypatch.setattr(telegram, "build_dispatcher", lambda: dp)
    await telegram.run_bot(scheduler_factory=lambda b: cast(Any, fake))
    assert order == ["start", "polling", "shutdown wait=False"]


async def test_run_bot_stops_the_scheduler_even_when_polling_crashes(monkeypatch):
    from app.bot import telegram

    bot = SimpleNamespace(
        set_my_commands=AsyncMock(),
        delete_webhook=AsyncMock(),
        session=SimpleNamespace(close=AsyncMock()),
    )
    stopped: list[int] = []
    fake = SimpleNamespace(
        running=True, start=lambda: None, shutdown=lambda wait: stopped.append(1)
    )
    dp = SimpleNamespace(start_polling=AsyncMock(side_effect=RuntimeError("net")))
    monkeypatch.setattr(telegram, "build_bot", lambda: bot)
    monkeypatch.setattr(telegram, "build_dispatcher", lambda: dp)
    with pytest.raises(RuntimeError):
        await telegram.run_bot(scheduler_factory=lambda b: cast(Any, fake))
    assert stopped == [1]
    bot.session.close.assert_awaited_once()


async def test_run_bot_skips_shutdown_of_a_scheduler_that_never_started(monkeypatch):
    from app.bot import telegram

    bot = SimpleNamespace(
        set_my_commands=AsyncMock(),
        delete_webhook=AsyncMock(),
        session=SimpleNamespace(close=AsyncMock()),
    )
    fake = SimpleNamespace(running=False, start=lambda: None, shutdown=lambda wait: 1 / 0)
    dp = SimpleNamespace(start_polling=AsyncMock())
    monkeypatch.setattr(telegram, "build_bot", lambda: bot)
    monkeypatch.setattr(telegram, "build_dispatcher", lambda: dp)
    await telegram.run_bot(scheduler_factory=lambda b: cast(Any, fake))


@pytest.mark.parametrize("enabled", [True, False])
async def test_main_gives_the_bot_a_scheduler_only_when_enabled(monkeypatch, enabled):
    from app import main as main_module
    from app.config import get_settings

    assert main_module.get_settings is get_settings
    run_bot, dispose = AsyncMock(), AsyncMock()
    monkeypatch.setattr(main_module, "run_bot", run_bot)
    monkeypatch.setattr(main_module, "setup_logging", lambda: None)
    monkeypatch.setattr(main_module, "engine", SimpleNamespace(dispose=dispose))
    monkeypatch.setattr(
        main_module, "get_settings", lambda: SimpleNamespace(scheduler_enabled=enabled)
    )
    await main_module.main()
    expected = main_module.build_scheduler if enabled else None
    run_bot.assert_awaited_once_with(scheduler_factory=expected)
