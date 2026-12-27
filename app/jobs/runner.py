import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.deps import AgentDeps, OutgoingFile
from app.agent.personas import load_role
from app.db.models import Schedule
from app.db.repositories import research as research_repo
from app.db.repositories import saved_reports as saved_repo
from app.db.repositories import schedules as schedules_repo
from app.db.repositories import users as users_repo
from app.documents.from_text import headings_of
from app.jobs.config import get_schedule_config
from app.jobs.daily_report import ReportResult, build_daily_report
from app.jobs.research_job import run_research_job
from app.jobs.timing import (
    DAILY,
    ONCE,
    ONCE_PERIOD,
    PREPARABLE,
    RESEARCH,
    due_period,
    once_status,
)
from app.security.identity import CurrentUser
from app.tools.report_to_word import convert_text

logger = logging.getLogger(__name__)

Sender = Callable[[int, str], Awaitable[None]]
FileSender = Callable[[int, OutgoingFile], Awaitable[None]]
Handler = Callable[[AsyncSession, CurrentUser, Schedule], Awaitable[ReportResult | str]]

HANDLERS: dict[str, Handler] = {
    DAILY: build_daily_report,
    ONCE: build_daily_report,
    RESEARCH: run_research_job,
}
STALE_AFTER = timedelta(minutes=30)
RESEARCH_CATCHUP_MINUTES = 6 * 60  # a research job may start late, but not days late
NO_WORD = "There is nothing new, so there is no Word file this time."
WORD_FAILED = "I could not make the Word file, so here is the report as a message:\n\n"
RESEARCH_FAILED = (
    "The research of your clients stopped because of an error. Ask me to research them again."
)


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
    if schedule.kind in (ONCE, RESEARCH):
        run_at = schedules_repo.run_at_of(schedule)
        if run_at is None:
            return MISSED  # broken row: switch it off
        research = schedule.kind == RESEARCH
        state = once_status(run_at, now, RESEARCH_CATCHUP_MINUTES if research else catchup_minutes)
        if state != "due":
            return MISSED if state == "missed" else None
        # A research job runs again and again until all clients are done: one period per try.
        return f"research-{(schedule.params or {}).get('attempt', 0)}" if research else ONCE_PERIOD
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


async def _deliver(
    session: AsyncSession,
    owner: CurrentUser,
    chat_id: int,
    schedule_id: uuid.UUID,
    kind: str,
    as_word: bool,
    text: str,
    send: Sender,
    send_file: FileSender | None,
) -> None:
    """Send the report as a message, or as a Word file when the schedule asks for one."""
    wants_word = as_word and kind in PREPARABLE
    sent = False
    if wants_word and not headings_of(text):
        await send(chat_id, f"{text}\n\n{NO_WORD}")
        return
    if wants_word and send_file is not None:
        deps = AgentDeps(session=session, user=owner, role=load_role(owner.role))
        try:
            made = await convert_text(deps, "report", "Client report", text)
            if made.get("created"):
                for file in deps.outbox:
                    await send_file(chat_id, file)
                sent = True
        except Exception:
            logger.exception("could not send the Word file of schedule %s", schedule_id)
    if not sent:
        await send(chat_id, (WORD_FAILED if wants_word else "") + text)
    if kind in PREPARABLE and headings_of(text):
        try:  # keep what the user was shown, so "give me this report in Word" works later
            await saved_repo.save_report(
                session, owner, "report", "Client report", text, headings_of(text)
            )
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("could not save the report of schedule %s", schedule_id)


# ---- sending (at the schedule's time) ------------------------------------------------------


async def run_due_schedules(
    session_factory: async_sessionmaker[AsyncSession],
    now: datetime,
    send: Sender,
    handlers: dict[str, Handler] | None = None,
    send_file: FileSender | None = None,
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
            outcomes.append(
                await _run_one(session_factory, schedule_id, period, send, handlers, send_file)
            )
        except Exception:
            logger.exception("job %s (%s) crashed", schedule_id, period)
    return outcomes


async def _run_one(
    session_factory: async_sessionmaker[AsyncSession],
    schedule_id: uuid.UUID,
    period: str,
    send: Sender,
    handlers: dict[str, Handler],
    send_file: FileSender | None = None,
) -> RunOutcome:
    config = get_schedule_config()
    async with session_factory() as session:
        if await schedules_repo.prep_status(session, schedule_id, period) == "running":
            return RunOutcome(schedule_id, period, "waiting")  # the report is almost ready

        run_id = await schedules_repo.claim_run(session, schedule_id, period)
        await session.commit()  # the claim is final, whatever happens next
        if run_id is None:
            return RunOutcome(schedule_id, period, "skipped")

        status, error, chat_id, kind, is_research = "failed", None, None, "report", False
        schedule_kind, as_word = "", False
        try:
            schedule = await session.get(Schedule, schedule_id)
            if schedule is None:
                raise LookupError("the schedule no longer exists")
            kind = schedule.kind.replace("_", " ")
            is_research = schedule.kind == RESEARCH
            schedule_kind = schedule.kind  # read now: a rollback below expires the row
            as_word = bool((schedule.params or {}).get("as_word"))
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
                        if attempt > 1:  # the rollback of the failed attempt expired the row
                            fresh = await session.get(Schedule, schedule_id, populate_existing=True)
                            if fresh is None:
                                raise LookupError("the schedule no longer exists")
                            schedule = fresh
                        text, finding_ids = _unpack(await handler(session, owner, schedule))
                        await session.commit()
                        break
                    except Exception as exc:  # noqa: BLE001 - one bad schedule must not stop the others
                        await session.rollback()
                        error = _short(exc)
                        logger.warning("job %s attempt %s failed: %s", schedule_id, attempt, error)
            if text is not None:
                if text:
                    await _deliver(
                        session,
                        owner,
                        chat_id,
                        schedule_id,
                        schedule_kind,
                        as_word,
                        text,
                        send,
                        send_file,
                    )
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
        if is_research:  # it comes back until every client is done, or it failed
            finished = (
                status == "failed" or current is None or not (current.params or {}).get("pending")
            )
        else:  # a one-time task never runs again, whether it worked or not
            finished = current is not None and current.kind == ONCE
        if finished:
            await schedules_repo.deactivate_schedule(session, schedule_id)
        await session.commit()

    if status == "failed" and chat_id is not None:
        notice = (
            RESEARCH_FAILED
            if is_research
            else f"I could not prepare your {kind} today. I will try again at the next scheduled time."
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
            if schedule.kind == RESEARCH:
                continue  # nothing to write ahead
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
