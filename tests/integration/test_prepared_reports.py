"""Reports are prepared a few minutes early and sent on time; findings count as shown only
after the message was really sent."""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import FindingDelivery, JobRun, Schedule
from app.db.repositories import research as research_repo
from app.db.repositories import schedules as repo
from app.jobs import runner as job_runner
from app.jobs import scheduler
from app.jobs.daily_report import ReportResult
from tests.factories import make_customer, make_tenant
from tests.helpers import text_reply, tool_call
from tests.integration.test_scheduled_report import (
    NOW,
    Sent,
    once_params,
    person,
    runs,
    schedule_for,
    session_factory,
    use_model,
)

SOON = NOW + timedelta(minutes=5)  # 09:10 Cairo, five minutes after NOW
PERIOD = "2026-12-12"


async def never_called(session, user, schedule):
    raise AssertionError("the report must not be written again")


async def result_handler(session, user, schedule):
    return ReportResult("prepared text", [])


async def prepare(
    session: AsyncSession, handlers: dict[str, job_runner.Handler], now: datetime = NOW
) -> list[job_runner.RunOutcome]:
    return await job_runner.prepare_upcoming(session_factory(session), now, handlers)


async def send_phase(
    session: AsyncSession,
    sent: job_runner.Sender,
    handlers: dict[str, job_runner.Handler],
    now: datetime = SOON,
) -> list[job_runner.RunOutcome]:
    return await job_runner.run_due_schedules(session_factory(session), now, sent, handlers)


async def test_report_due_in_a_few_minutes_is_prepared_then_sent_without_new_work(session):
    user = await person(session, telegram=5)
    schedule = await schedule_for(session, user, run_time="09:10")
    handlers: dict[str, job_runner.Handler] = {"daily_report": result_handler}

    outcomes = await prepare(session, handlers)
    assert [o.status for o in outcomes] == ["prepared"]
    assert repo.prepared_for(schedule, PERIOD) == ("prepared text", [])
    assert await repo.prep_status(session, schedule.id, PERIOD) == "done"

    # the time has come: the stored text is sent, the handler is not called again
    sent = Sent()
    outcomes = await send_phase(session, sent, {"daily_report": never_called})
    assert [o.status for o in outcomes] == ["done"] and sent.messages == [(5, "prepared text")]
    await session.refresh(schedule)
    assert "prepared" not in schedule.params  # cleaned up after sending


async def test_nothing_is_prepared_for_schedules_that_are_far_away_or_due_now(session):
    user = await person(session)
    await schedule_for(session, user, run_time="09:30")  # 25 minutes away
    await schedule_for(session, user, run_time="09:05")  # due right now
    assert await prepare(session, {"daily_report": never_called}) == []


async def test_one_time_reports_are_prepared_too(session):
    user = await person(session, telegram=6)
    schedule = await schedule_for(session, user, kind="one_time_report", params=once_params(3))
    assert [o.status for o in await prepare(session, {"one_time_report": result_handler})] == [
        "prepared"
    ]
    assert repo.prepared_for(schedule, "once") is not None
    sent = Sent()
    await send_phase(session, sent, {"one_time_report": never_called}, NOW + timedelta(minutes=3))
    assert sent.messages == [(6, "prepared text")]
    await session.refresh(schedule)
    assert not schedule.is_active


async def test_a_report_is_prepared_only_once(session):
    user = await person(session)
    await schedule_for(session, user, run_time="09:10")
    calls = []

    async def counting(session, user, schedule):
        calls.append(1)
        return ReportResult("x")

    await prepare(session, {"daily_report": counting})
    again = await prepare(session, {"daily_report": counting}, NOW + timedelta(seconds=30))
    assert len(calls) == 1 and [o.status for o in again] == ["skipped"]


async def test_failed_preparation_is_not_final_the_sender_writes_the_report(session):
    user = await person(session, telegram=7)
    await schedule_for(session, user, run_time="09:10")

    async def fails(session, user, schedule):
        raise ValueError("model is down")

    outcomes = await prepare(session, {"daily_report": fails})
    assert (
        outcomes[0].status == "failed"
        and outcomes[0].error is not None
        and "model is down" in outcomes[0].error
    )
    sent = Sent()
    done = await send_phase(session, sent, {"daily_report": result_handler})
    assert [o.status for o in done] == ["done"] and sent.messages == [(7, "prepared text")]


async def test_sender_waits_while_the_report_is_still_being_prepared(session):
    user = await person(session)
    schedule = await schedule_for(session, user, run_time="09:10")
    await repo.claim_run(session, schedule.id, PERIOD + repo.PREP_SUFFIX)  # status: running
    sent = Sent()
    outcomes = await send_phase(session, sent, {"daily_report": never_called})
    assert [o.status for o in outcomes] == ["waiting"] and sent.messages == []
    assert [r.period_key for r in await runs(session)] == [PERIOD + repo.PREP_SUFFIX]


async def test_a_preparation_that_never_finished_is_ignored_after_ten_minutes(session):
    user = await person(session, telegram=8)
    schedule = await schedule_for(session, user, run_time="09:10")
    await repo.claim_run(session, schedule.id, PERIOD + repo.PREP_SUFFIX)
    await session.flush()
    stuck = (await runs(session))[0]
    stuck.created_at = datetime.now(UTC) - timedelta(minutes=11)
    await session.flush()
    assert await repo.prep_status(session, schedule.id, PERIOD) == "failed"
    sent = Sent()
    outcomes = await send_phase(session, sent, {"daily_report": result_handler})
    assert [o.status for o in outcomes] == ["done"] and sent.messages


async def test_prepared_text_of_another_day_is_not_used(session):
    user = await person(session)
    schedule = await schedule_for(session, user, run_time="09:10")
    repo.save_prepared(schedule, "2026-12-11", "yesterday", [])
    await session.flush()
    sent = Sent()
    await send_phase(session, sent, {"daily_report": result_handler})
    assert sent.messages[0][1] == "prepared text"


async def test_prepared_data_that_is_broken_is_ignored(session):
    schedule = Schedule(params={"prepared": {"period": PERIOD, "text": ""}})
    assert repo.prepared_for(schedule, PERIOD) is None
    schedule = Schedule(params={"prepared": "junk"})
    assert repo.prepared_for(schedule, PERIOD) is None
    schedule = Schedule(params={"prepared": {"period": PERIOD, "text": "t", "finding_ids": ["x"]}})
    assert repo.prepared_for(schedule, PERIOD) == ("t", [])
    repo.clear_prepared(Schedule(params={}))  # nothing to clear is fine
    repo.clear_prepared(Schedule(params=None))


async def test_findings_are_marked_shown_only_after_a_successful_send(session):
    tenant = await make_tenant(session)
    user = await person(session, tenant, telegram=9)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[user])
    finding = await research_repo.add_finding(
        session, user, "T", "S", "https://a.com/1", None, customer.id
    )
    schedule = await schedule_for(session, user, run_time="09:10")
    finding_id = finding.id  # read now: a rollback later expires the object

    async def with_findings(session, owner, schedule):
        return ReportResult("report", [finding_id])

    await prepare(session, {"daily_report": with_findings})
    assert (await session.execute(select(FindingDelivery))).first() is None  # not yet

    async def dead_send(chat_id, text):
        raise RuntimeError("telegram is down")

    await job_runner.run_due_schedules(
        session_factory(session), SOON, dead_send, {"daily_report": never_called}
    )
    assert (await session.execute(select(FindingDelivery))).first() is None  # still not shown
    assert schedule.id

    other = await schedule_for(session, user, run_time="09:11")
    await job_runner.run_due_schedules(
        session_factory(session), SOON + timedelta(minutes=1), Sent(), {"daily_report": with_findings}
    )
    marks = (await session.execute(select(FindingDelivery))).scalars().all()
    assert [m.finding_id for m in marks] == [finding_id] and other.id


async def test_failing_to_mark_findings_does_not_turn_a_sent_report_into_a_failure(
    session, monkeypatch, caplog
):
    user = await person(session)
    await schedule_for(session, user)

    async def broken(*args, **kwargs):
        raise RuntimeError("db")

    monkeypatch.setattr(research_repo, "mark_delivered", broken)
    sent = Sent()
    with caplog.at_level(logging.ERROR):
        outcomes = await job_runner.run_due_schedules(
            session_factory(session), NOW, sent, {"daily_report": result_handler}
        )
    assert outcomes[0].status == "done" and len(sent.messages) == 1
    assert "could not mark the findings" in caplog.text


async def test_the_report_job_reads_findings_but_leaves_marking_to_the_sender(session, monkeypatch):
    from app.jobs import daily_report

    tenant = await make_tenant(session)
    user = await person(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", web_links={}, assigned_to=[user])
    finding = await research_repo.add_finding(
        session, user, "T", "S", "https://a.com/1", None, customer.id
    )
    schedule = await schedule_for(session, user)
    use_model(
        monkeypatch, tool_call("recent_findings", days=7, only_new=True), text_reply("Report")
    )
    result = await daily_report.build_daily_report(session, user, schedule)
    assert result.text == "Report" and result.finding_ids == [finding.id]
    assert (await session.execute(select(FindingDelivery))).first() is None


async def test_prepare_problems_are_handled(session, monkeypatch, caplog):
    first = await person(session)
    schedule = await schedule_for(session, first, run_time="09:10")
    inactive = await person(session, active=False, telegram=112)
    await schedule_for(session, inactive, run_time="09:10")
    unknown = await person(session, telegram=113)
    await schedule_for(session, unknown, run_time="09:10", kind="mystery")
    outcomes = await prepare(session, {"daily_report": result_handler})
    by_error = sorted((o.status, (o.error or "")[:40]) for o in outcomes)
    assert [s for s, _ in by_error].count("prepared") == 1
    assert any("owner is not active" in e for _, e in by_error)
    assert any("unknown job type" in e for _, e in by_error)

    # schedule that disappears while being prepared
    real_get = type(session).get

    async def get_none(self, model, key, *a, **k):
        return None if model is Schedule else await real_get(self, model, key, *a, **k)

    gone = await person(session, telegram=114)
    await schedule_for(session, gone, run_time="09:10")
    monkeypatch.setattr(type(session), "get", get_none)
    again = await prepare(session, {"daily_report": result_handler}, NOW + timedelta(seconds=40))
    assert any("no longer exists" in (o.error or "") for o in again)
    monkeypatch.undo()
    assert schedule.id


async def test_a_crash_while_preparing_one_report_does_not_stop_the_others(
    session, monkeypatch, caplog
):
    first = await person(session, telegram=121)
    second = await person(session, telegram=122)
    await schedule_for(session, first, run_time="09:10")
    await schedule_for(session, second, run_time="09:10")
    real = job_runner._prepare_one
    seen = []

    async def flaky(factory, schedule_id, period, handlers):
        seen.append(schedule_id)
        if len(seen) == 1:
            raise RuntimeError("db hiccup")
        return await real(factory, schedule_id, period, handlers)

    monkeypatch.setattr(job_runner, "_prepare_one", flaky)
    with caplog.at_level(logging.ERROR):
        outcomes = await prepare(session, {"daily_report": result_handler})
    assert len(outcomes) == 1 and "crashed" in caplog.text


async def test_default_handlers_are_used_when_preparing_without_handlers(session):
    assert await job_runner.prepare_upcoming(session_factory(session), NOW) == []


async def test_last_run_in_the_list_ignores_preparation_rows(session):
    user = await person(session)
    schedule = await schedule_for(session, user)
    await repo.claim_run(session, schedule.id, "2026-12-12")
    await repo.claim_run(session, schedule.id, "2026-12-12" + repo.PREP_SUFFIX)
    [(listed, last)] = await repo.list_user_schedules(session, user)
    assert listed.id == schedule.id and last is not None and last.period_key == "2026-12-12"
    all_runs = await runs(session)
    assert all(isinstance(r, JobRun) for r in all_runs)


async def test_prepare_tick_never_raises(monkeypatch, caplog):
    from unittest.mock import AsyncMock

    called = AsyncMock()
    monkeypatch.setattr(scheduler, "prepare_upcoming", called)
    await scheduler.prepare_tick()
    called.assert_awaited_once()
    assert called.await_args is not None
    assert called.await_args.args[0] is scheduler.SessionLocal

    monkeypatch.setattr(scheduler, "prepare_upcoming", AsyncMock(side_effect=RuntimeError("db")))
    with caplog.at_level(logging.ERROR):
        await scheduler.prepare_tick()
    assert "prepare tick failed" in caplog.text
