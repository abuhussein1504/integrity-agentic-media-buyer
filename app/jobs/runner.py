import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Schedule
from app.db.repositories import research as research_repo
from app.db.repositories import schedules as schedules_repo
from app.db.repositories import users as users_repo
from app.jobs.config import get_schedule_config
from app.jobs.daily_report import ReportResult, build_daily_report
from app.jobs.timing import DAILY, ONCE, ONCE_PERIOD, due_period, once_status
from app.security.identity import CurrentUser

logger = logging.getLogger(__name__)

Sender = Callable[[int, str], Awaitable[None]]
Handler = Callable[[AsyncSession, CurrentUser, Schedule], Awaitable[ReportResult | str]]

HANDLERS: dict[str, Handler] = {DAILY: build_daily_report, ONCE: build_daily_report}
STALE_AFTER = timedelta(minutes=30)


@dataclass(frozen=True)
class RunOutcome:
    schedule_id: object
    period: str
    status: str  # done, failed, skipped, waiting, prepared
    error: str | None = None


MISSED = "missed"


def _period_if_due(schedule: Schedule, now: datetime, catchup_minutes: int) -> str | None:
    """The period key if the schedule must run at `now`, MISSED for a one-time task that is
    too late to run, otherwise None."""
    if schedule.kind == ONCE:
        run_at = schedules_repo.run_at_of(schedule)
        if run_at is None:
            return MISSED  # broken row: switch it off
        state = once_status(run_at, now, catchup_minutes)
        return ONCE_PERIOD if state == "due" else (MISSED if state == "missed" else None)
    return due_period(
        schedule.run_time,
        schedule.timezone,
        now,
        catchup_minutes,
        schedules_repo.not_before_of(schedule),
    )


def _short(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:300]}"


def _unpack(result: ReportResult | str) -> tuple[str, list[uuid.UUID]]:
    if isinstance(result, str):
        return result, []
    return result.text, list(result.finding_ids)


# ---- sending (at the schedule's time) ------------------------------------------------------


async def run_due_schedules(
    session_factory: async_sessionmaker[AsyncSession],
    now: datetime,
    send: Sender,
    handlers: dict[str, Handler] | None = None,
) -> list[RunOutcome]:
    """Send every schedule that is due at `now`. Called once a minute, at the start of it."""
    handlers = HANDLERS if handlers is None else handlers
    config = get_schedule_config()

    async with session_factory() as session:
        await schedules_repo.fail_stale_runs(session, now - STALE_AFTER)
        due = []
        for schedule in await schedules_repo.active_schedules(session):
            period = _period_if_due(schedule, now, config.catchup_minutes)
            if period == MISSED:  # a one-time task whose time passed while the app was off
                await schedules_repo.deactivate_schedule(session, schedule.id)
            elif period is not None:
                due.append((schedule.id, period))
        await session.commit()

    outcomes = []
    for schedule_id, period in due:  # one after another: the model and the web are rate limited
        try:
            outcomes.append(await _run_one(session_factory, schedule_id, period, send, handlers))
        except Exception:
            logger.exception("job %s (%s) crashed", schedule_id, period)
    return outcomes


async def _run_one(
    session_factory: async_sessionmaker[AsyncSession],
    schedule_id: uuid.UUID,
    period: str,
    send: Sender,
    handlers: dict[str, Handler],
) -> RunOutcome:
    config = get_schedule_config()
    async with session_factory() as session:
        if await schedules_repo.prep_status(session, schedule_id, period) == "running":
            return RunOutcome(schedule_id, period, "waiting")  # the report is almost ready

        run_id = await schedules_repo.claim_run(session, schedule_id, period)
        await session.commit()  # the claim is final, whatever happens next
        if run_id is None:
            return RunOutcome(schedule_id, period, "skipped")

        status, error, chat_id, kind, is_once = "failed", None, None, "report", False
        try:
            schedule = await session.get(Schedule, schedule_id)
            if schedule is None:
                raise LookupError("the schedule no longer exists")
            kind = schedule.kind.replace("_", " ")
            is_once = schedule.kind == ONCE
            owner = await users_repo.get_current_user_by_id(session, schedule.user_id)
            if owner is None:
                await schedules_repo.deactivate_schedule(session, schedule_id)
                await session.commit()  # keep this: the error below rolls back everything else
                raise LookupError("the owner is not active, so the schedule was stopped")
            chat_id = await users_repo.get_telegram_id(session, owner.id)
            if chat_id is None:
                raise LookupError("the owner has no Telegram account")
            handler = handlers.get(schedule.kind)
            if handler is None:
                raise LookupError(f"unknown job type {schedule.kind}")

            text: str | None = None
            finding_ids: list[uuid.UUID] = []
            prepared = schedules_repo.prepared_for(schedule, period)
            if prepared is not None:  # made a few minutes ago: just send it
                text, finding_ids = prepared
            else:
                for attempt in range(1, config.job_attempts + 1):
                    try:
                        text, finding_ids = _unpack(await handler(session, owner, schedule))
                        await session.commit()
                        break
                    except Exception as exc:  # noqa: BLE001 - one bad schedule must not stop the others
                        await session.rollback()
                        error = _short(exc)
                        logger.warning("job %s attempt %s failed: %s", schedule_id, attempt, error)
            if text is not None:
                await send(chat_id, text)
                status, error = "done", None
                try:  # only now are the findings "shown": a failed send loses nothing
                    await research_repo.mark_delivered(session, owner, finding_ids)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    logger.exception("could not mark the findings of job %s as shown", schedule_id)
        except Exception as exc:  # noqa: BLE001 - a failed job is reported, never crashes the tick
            await session.rollback()
            error = _short(exc)
            logger.warning("job %s failed: %s", schedule_id, error)

        await schedules_repo.finish_run(session, run_id, status, error)
        current = await session.get(Schedule, schedule_id)
        if current is not None:
            schedules_repo.clear_prepared(current)
        if is_once:  # a one-time task never runs again, whether it worked or not
            await schedules_repo.deactivate_schedule(session, schedule_id)
        await session.commit()

    if status == "failed" and chat_id is not None:
        notice = (
            f"I could not prepare your {kind} today. I will try again at the next scheduled time."
        )
        try:
            await send(chat_id, notice)
        except Exception:
            logger.exception("could not tell the owner that job %s failed", schedule_id)
    return RunOutcome(schedule_id, period, status, error)


# ---- preparing (a few minutes before the time) -------------------------------------------


async def prepare_upcoming(
    session_factory: async_sessionmaker[AsyncSession],
    now: datetime,
    handlers: dict[str, Handler] | None = None,
) -> list[RunOutcome]:
    """Write the reports that are due in the next few minutes, so sending them is instant."""
    handlers = HANDLERS if handlers is None else handlers
    config = get_schedule_config()
    soon = now + timedelta(minutes=config.prepare_minutes)

    async with session_factory() as session:
        todo = []
        for schedule in await schedules_repo.active_schedules(session):
            if _period_if_due(schedule, now, config.catchup_minutes) is not None:
                continue  # due right now: the sending job takes it
            period = _period_if_due(schedule, soon, config.catchup_minutes)
            if period is not None and period != MISSED:
                todo.append((schedule.id, period))
        await session.commit()

    outcomes = []
    for schedule_id, period in todo:
        try:
            outcomes.append(await _prepare_one(session_factory, schedule_id, period, handlers))
        except Exception:
            logger.exception("preparing %s (%s) crashed", schedule_id, period)
    return outcomes


async def _prepare_one(
    session_factory: async_sessionmaker[AsyncSession],
    schedule_id: uuid.UUID,
    period: str,
    handlers: dict[str, Handler],
) -> RunOutcome:
    async with session_factory() as session:
        prep_id = await schedules_repo.claim_run(
            session, schedule_id, period + schedules_repo.PREP_SUFFIX
        )
        await session.commit()
        if prep_id is None:
            return RunOutcome(schedule_id, period, "skipped")

        status, error = "failed", None
        try:
            schedule = await session.get(Schedule, schedule_id)
            if schedule is None:
                raise LookupError("the schedule no longer exists")
            owner = await users_repo.get_current_user_by_id(session, schedule.user_id)
            if owner is None:
                raise LookupError("the owner is not active")
            handler = handlers.get(schedule.kind)
            if handler is None:
                raise LookupError(f"unknown job type {schedule.kind}")
            text, finding_ids = _unpack(await handler(session, owner, schedule))
            schedules_repo.save_prepared(schedule, period, text, finding_ids)
            await session.commit()
            status = "prepared"
        except Exception as exc:  # noqa: BLE001 - a failed preparation falls back to building at send time
            await session.rollback()
            error = _short(exc)
            logger.warning("preparing job %s failed: %s", schedule_id, error)
        # A failed preparation is not final: the sending job writes the report itself.
        await schedules_repo.finish_run(
            session, prep_id, "done" if status == "prepared" else "failed", error
        )
        await session.commit()
    return RunOutcome(schedule_id, period, status, error)
