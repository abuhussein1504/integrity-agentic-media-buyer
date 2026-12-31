import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import JobRun, Schedule
from app.jobs.timing import RESEARCH
from app.security.identity import CurrentUser

MAX_ACTIVE_PER_USER = 10
PREP_SUFFIX = ":prep"  # a job_runs row with this period key means "report being prepared"


def _client_ids(params: dict[str, Any] | None) -> list[str]:
    """Client ids a schedule is about (empty = all clients). Reads the old single-id form too."""
    params = params or {}
    ids = list(params.get("client_ids") or [])
    if not ids and params.get("client_id"):
        ids = [params["client_id"]]
    return sorted(str(i) for i in ids)


def client_ids_of(schedule: Schedule) -> list[str]:
    return _client_ids(schedule.params)


def client_names_of(schedule: Schedule) -> list[str]:
    params = schedule.params or {}
    names = list(params.get("client_names") or [])
    if not names and params.get("client_name"):
        names = [params["client_name"]]
    return [str(n) for n in names]


async def count_active(session: AsyncSession, user: CurrentUser) -> int:
    stmt = (
        select(func.count())
        .select_from(Schedule)
        .where(
            Schedule.user_id == user.id,
            Schedule.tenant_id == user.tenant_id,
            Schedule.is_active.is_(True),
            Schedule.kind != RESEARCH,
        )
    )
    return int((await session.execute(stmt)).scalar_one())


async def create_schedule(
    session: AsyncSession,
    user: CurrentUser,
    kind: str,
    run_time: str,
    timezone: str,
    params: dict[str, Any],
) -> tuple[Schedule, bool]:
    """Add a schedule. A user can have many. Returns (schedule, created).

    Asking for exactly the same thing twice (same kind, time, zone and client) gives back the
    schedule that already exists instead of making a duplicate.
    """
    stmt = select(Schedule).where(
        Schedule.user_id == user.id,
        Schedule.tenant_id == user.tenant_id,
        Schedule.kind == kind,
        Schedule.run_time == run_time,
        Schedule.timezone == timezone,
        Schedule.is_active.is_(True),
    )
    for existing in (await session.execute(stmt)).scalars():
        same_client = _client_ids(existing.params) == _client_ids(params) and bool(
            (existing.params or {}).get("as_word")
        ) == bool(params.get("as_word"))
        same_moment = (existing.params or {}).get("run_at") == params.get("run_at")
        if same_client and same_moment:
            return existing, False
    schedule = Schedule(
        tenant_id=user.tenant_id,
        user_id=user.id,
        kind=kind,
        run_time=run_time,
        timezone=timezone,
        params=params,
        is_active=True,
    )
    session.add(schedule)
    await session.flush()
    return schedule, True


async def list_user_schedules(
    session: AsyncSession, user: CurrentUser, limit: int = 20
) -> list[tuple[Schedule, JobRun | None]]:
    """The user's own ACTIVE schedules with the latest run of each."""
    stmt = (
        select(Schedule)
        .where(
            Schedule.user_id == user.id,
            Schedule.tenant_id == user.tenant_id,
            Schedule.is_active.is_(True),
            Schedule.kind != RESEARCH,
        )
        .order_by(Schedule.created_at)
        .limit(limit)
    )
    schedules = list((await session.execute(stmt)).scalars())
    result: list[tuple[Schedule, JobRun | None]] = []
    for schedule in schedules:
        run_stmt = (
            select(JobRun)
            .where(JobRun.schedule_id == schedule.id, JobRun.period_key.not_like("%" + PREP_SUFFIX))
            .order_by(JobRun.period_key.desc())
            .limit(1)
        )
        result.append((schedule, (await session.execute(run_stmt)).scalar_one_or_none()))
    return result


async def stop_user_schedule(
    session: AsyncSession, user: CurrentUser, schedule_id: uuid.UUID
) -> Schedule | None:
    """Stop one of the user's own active schedules. Another user's id gives None."""
    stmt = select(Schedule).where(
        Schedule.id == schedule_id,
        Schedule.user_id == user.id,
        Schedule.tenant_id == user.tenant_id,
        Schedule.is_active.is_(True),
    )
    schedule = (await session.execute(stmt)).scalar_one_or_none()
    if schedule is None:
        return None
    schedule.is_active = False
    await session.flush()
    return schedule


async def active_schedules(session: AsyncSession) -> list[Schedule]:
    stmt = select(Schedule).where(Schedule.is_active.is_(True))
    return list((await session.execute(stmt)).scalars())


async def deactivate_schedule(session: AsyncSession, schedule_id: uuid.UUID) -> None:
    await session.execute(
        update(Schedule).where(Schedule.id == schedule_id).values(is_active=False)
    )


def _time_param(schedule: Schedule, key: str) -> datetime | None:
    raw: Any = (schedule.params or {}).get(key)
    try:
        return datetime.fromisoformat(raw) if raw else None
    except (TypeError, ValueError):
        return None


def not_before_of(schedule: Schedule) -> datetime | None:
    return _time_param(schedule, "not_before")


def run_at_of(schedule: Schedule) -> datetime | None:
    return _time_param(schedule, "run_at")


async def claim_run(
    session: AsyncSession, schedule_id: uuid.UUID, period_key: str
) -> uuid.UUID | None:
    """Try to take today's run. Returns the run id, or None if it was already taken.

    The database enforces one run per schedule and period, so even two app processes can
    never both run the same report.
    """
    stmt = (
        pg_insert(JobRun)
        .values(id=uuid.uuid4(), schedule_id=schedule_id, period_key=period_key, status="running")
        .on_conflict_do_nothing(constraint="uq_run_schedule_period")
        .returning(JobRun.id)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def finish_run(
    session: AsyncSession, run_id: uuid.UUID, status: str, error: str | None = None
) -> None:
    await session.execute(
        update(JobRun)
        .where(JobRun.id == run_id)
        .values(status=status, error=error, finished_at=datetime.now(UTC))
    )


async def fail_stale_runs(session: AsyncSession, started_before: datetime) -> int:
    """A run still 'running' long after it started was cut off by a restart or crash."""
    result = await session.execute(
        update(JobRun)
        .where(JobRun.status == "running", JobRun.created_at < started_before)
        .values(
            status="failed", error="interrupted (the app stopped)", finished_at=datetime.now(UTC)
        )
    )
    return result.rowcount or 0  # type: ignore[attr-defined]


PREP_STALE_AFTER = timedelta(minutes=10)


async def prep_status(session: AsyncSession, schedule_id: uuid.UUID, period: str) -> str | None:
    """'running', 'done' or 'failed' for the preparation of this period, or None.

    A preparation still 'running' after 10 minutes counts as failed (the app was restarted).
    """
    stmt = select(JobRun.status, JobRun.created_at).where(
        JobRun.schedule_id == schedule_id, JobRun.period_key == period + PREP_SUFFIX
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    status, started = row
    if status == "running" and datetime.now(UTC) - started > PREP_STALE_AFTER:
        return "failed"
    return status


def save_prepared(schedule: Schedule, period: str, text: str, finding_ids: list[uuid.UUID]) -> None:
    """Keep a finished report on the schedule until its time comes."""
    schedule.params = {
        **(schedule.params or {}),
        "prepared": {"period": period, "text": text, "finding_ids": [str(i) for i in finding_ids]},
    }


def prepared_for(schedule: Schedule, period: str) -> tuple[str, list[uuid.UUID]] | None:
    prepared = (schedule.params or {}).get("prepared")
    if not isinstance(prepared, dict) or prepared.get("period") != period:
        return None
    text = prepared.get("text")
    if not isinstance(text, str) or not text:
        return None
    try:
        ids = [uuid.UUID(str(i)) for i in prepared.get("finding_ids") or []]
    except ValueError:
        ids = []
    return text, ids


def clear_prepared(schedule: Schedule) -> None:
    if "prepared" in (schedule.params or {}):
        schedule.params = {k: v for k, v in schedule.params.items() if k != "prepared"}


async def active_research(session: AsyncSession, user: CurrentUser) -> Schedule | None:
    """The user's background research job that is still running, if any."""
    stmt = select(Schedule).where(
        Schedule.user_id == user.id,
        Schedule.tenant_id == user.tenant_id,
        Schedule.kind == RESEARCH,
        Schedule.is_active.is_(True),
    )
    return (await session.execute(stmt)).scalars().first()


async def recent_runs(
    session: AsyncSession, user: CurrentUser, limit: int = 20
) -> list[tuple[JobRun, Schedule]]:
    stmt = (
        select(JobRun, Schedule)
        .join(Schedule, Schedule.id == JobRun.schedule_id)
        .where(
            Schedule.user_id == user.id,
            Schedule.tenant_id == user.tenant_id,
            JobRun.period_key.not_like("%" + PREP_SUFFIX),
        )
        .order_by(JobRun.created_at.desc())
        .limit(limit)
    )
    return [(run, schedule) for run, schedule in (await session.execute(stmt)).all()]
