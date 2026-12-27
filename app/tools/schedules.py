import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories import schedules as schedules_repo
from app.db.repositories.audit import log_action
from app.jobs.config import get_schedule_config
from app.jobs.timing import ONCE, load_timezone, next_run, normalize_time
from app.tools.named import client_named, wants_word
from app.tools.resolve import resolve_client

TZ_NAME = re.compile(r"[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+)+")
NOT_FOUND = "Schedule not found."
MAX_CLIENTS = 10
MAX_MINUTES = 7 * 24 * 60
TOO_MANY = (
    f"You already have {schedules_repo.MAX_ACTIVE_PER_USER} active schedules. "
    "Stop one first (list them, then stop the one you do not need)."
)


def _saved_timezone(deps: AgentDeps) -> str | None:
    """The time zone the user saved in their preferences, if it is a real one."""
    match = TZ_NAME.search(deps.memories.get("timezone", ""))
    return match.group(0) if match and load_timezone(match.group(0)) else None


async def create_schedule(
    ctx: RunContext[AgentDeps],
    job_type: Literal["daily_report", "one_time_report"] = "daily_report",
    time: str | None = None,
    in_minutes: int | None = None,
    timezone: str | None = None,
    clients: list[str] | None = None,
    as_word: bool = False,
) -> dict[str, Any]:
    """Send the user a report in Telegram later (daily, or once).

    "in 2 minutes" -> job_type one_time_report with in_minutes. "at 17:30" -> time.
    Leave `clients` empty unless the user NAMES clients in this very message.
    Set `as_word` only when the user asks for a Word file.

    Args:
        job_type: "daily_report" (every day) or "one_time_report" (once).
        time: 24-hour time, for example "09:00".
        in_minutes: Run once, this many minutes from now (1 to 10080).
        timezone: Leave empty (the saved time zone is used). Never ask the user for it.
        clients: Names the user said in this message. Empty means all clients.
        as_word: True only if the user wants a Word file.
    """
    deps = ctx.deps
    defaults = get_schedule_config()
    now = datetime.now(UTC)

    zone_name = (timezone or _saved_timezone(deps) or defaults.timezone).strip()
    if load_timezone(zone_name) is None:
        return {"error": "I do not know that time zone. Use a name like Africa/Cairo."}

    as_word = as_word and wants_word(deps)
    params: dict[str, Any] = {}
    wanted = [c for c in (clients or []) if c and c.strip()]
    if len(wanted) > MAX_CLIENTS:
        return {"error": f"Choose at most {MAX_CLIENTS} clients for one report."}
    chosen: dict[str, str] = {}
    for query in wanted:
        found, error = await resolve_client(deps, query)
        if error is not None or found is None:
            return error or {"error": "Client not found."}
        if not client_named(deps, query, found.name):
            continue
        chosen[str(found.id)] = found.name
    if chosen:
        params["client_ids"] = sorted(chosen)
        params["client_names"] = [chosen[i] for i in sorted(chosen)]

    if as_word:
        params["as_word"] = True
    if in_minutes is not None and time is None:
        job_type = ONCE
    if job_type == ONCE:
        if (in_minutes is None) == (time is None):
            return {"error": "For a one-time report give either in_minutes or a time, not both."}
        if in_minutes is not None:
            if not 1 <= in_minutes <= MAX_MINUTES:
                return {"error": "in_minutes must be between 1 and 10080 (one week)."}
            run_at = now + timedelta(minutes=in_minutes)
            if run_at.second or run_at.microsecond:
                run_at = run_at.replace(second=0, microsecond=0) + timedelta(minutes=1)
            run_time = run_at.astimezone(load_timezone(zone_name)).strftime("%H:%M")  # type: ignore[arg-type]
        else:
            run_time = normalize_time(time or "") or ""
            upcoming = next_run(run_time, zone_name, now) if run_time else None
            if upcoming is None:
                return {"error": "The time must look like 09:00 (24-hour format)."}
            run_at = upcoming.astimezone(UTC)
        params["run_at"] = run_at.isoformat()
    else:
        daily_time = normalize_time(time) if time else normalize_time(defaults.daily_report_at)
        if daily_time is None:
            return {"error": "The time must look like 09:00 (24-hour format)."}
        run_time = daily_time
        params["not_before"] = now.isoformat()

    if (
        await schedules_repo.count_active(deps.session, deps.user)
        >= schedules_repo.MAX_ACTIVE_PER_USER
    ):
        return {"error": TOO_MANY}

    schedule, created = await schedules_repo.create_schedule(
        deps.session, deps.user, job_type, run_time, zone_name, params
    )
    await log_action(
        deps.session,
        deps.user,
        "tool.create_schedule",
        target_type="schedule",
        target_id=str(schedule.id),
        details={
            "job_type": job_type,
            "time": run_time,
            "timezone": zone_name,
            "clients": params.get("client_names"),
            "as_word": as_word,
            "created": created,
        },
    )
    if job_type == ONCE:
        first_run = datetime.fromisoformat(schedule.params["run_at"])
    else:
        first_run = next_run(run_time, zone_name, now)  # type: ignore[assignment]
    local = first_run.astimezone(load_timezone(zone_name)) if first_run else None  # type: ignore[arg-type]
    deps.forced_reply = _confirmation(created, job_type, local, zone_name, params, as_word)
    return {
        "created" if created else "already_exists": True,
        "schedule_id": str(schedule.id),
        "job_type": job_type,
        "time": run_time,
        "timezone": zone_name,
        "client": ", ".join(params.get("client_names") or []) or "all clients",
        "format": "Word file" if as_word else "message",
        "next_run": local.isoformat(timespec="minutes") if local else None,
    }


async def list_schedules(ctx: RunContext[AgentDeps]) -> dict[str, Any]:
    """List the user's own active schedules (daily and one-time) and how the last run went."""
    deps = ctx.deps
    rows = await schedules_repo.list_user_schedules(deps.session, deps.user)
    await log_action(deps.session, deps.user, "tool.list_schedules", details={"count": len(rows)})
    items = []
    for schedule, run in rows:
        item: dict[str, Any] = {
            "schedule_id": str(schedule.id),
            "job_type": schedule.kind,
            "time": schedule.run_time,
            "timezone": schedule.timezone,
            "client": ", ".join(schedules_repo.client_names_of(schedule)) or "all clients",
            "format": "Word file" if (schedule.params or {}).get("as_word") else "message",
            "last_run": {"day": run.period_key, "status": run.status} if run else None,
        }
        run_at = schedules_repo.run_at_of(schedule)
        zone = load_timezone(schedule.timezone)
        if schedule.kind == ONCE and run_at is not None and zone is not None:
            item["runs_at"] = run_at.astimezone(zone).isoformat(timespec="minutes")
        items.append(item)
    return {"schedules": items}


async def stop_schedule(ctx: RunContext[AgentDeps], schedule_id: str) -> dict[str, Any]:
    """Stop one of the user's schedules. Use the schedule_id from list_schedules.

    Args:
        schedule_id: The id of the schedule to stop.
    """
    deps = ctx.deps
    try:
        parsed = uuid.UUID(schedule_id.strip())
    except ValueError:
        return {"error": NOT_FOUND}
    schedule = await schedules_repo.stop_user_schedule(deps.session, deps.user, parsed)
    if schedule is None:
        return {"error": NOT_FOUND}
    await log_action(
        deps.session,
        deps.user,
        "tool.stop_schedule",
        target_type="schedule",
        target_id=str(schedule.id),
        details={"job_type": schedule.kind},
    )
    return {"stopped": True, "schedule_id": str(schedule.id), "job_type": schedule.kind}


def _confirmation(
    created: bool,
    job_type: str,
    local: datetime | None,
    zone_name: str,
    params: dict[str, Any],
    as_word: bool,
) -> str:
    """What the user is told after a schedule is made. Written by code, so it is always exact."""
    who = ", ".join(params.get("client_names") or []) or "all your clients"
    form = "as a Word file" if as_word else "as a message"
    if job_type == ONCE:
        when = f"at {local:%H:%M}" if local else "soon"
        if local and local.date() != datetime.now(local.tzinfo).date():
            when = f"on {local:%Y-%m-%d} " + when
    else:
        when = f"every day at {local:%H:%M}" if local else "every day"
    kind = "daily" if job_type != ONCE else "one-time"
    start = "Done." if created else "You already have this one."
    return f"{start} Your {kind} report for {who} will be sent {form} {when} ({zone_name})."
