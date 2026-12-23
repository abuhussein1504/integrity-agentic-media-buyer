import re
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
DAILY = "daily_report"
ONCE = "one_time_report"
ONCE_PERIOD = "once"
RESEARCH = "research_job"  # background research of many clients (not a report)
PREPARABLE = (DAILY, ONCE)  # reports can be written a few minutes before their time


def normalize_time(text: str) -> str | None:
    """'9:00' -> '09:00'. Returns None when it is not a valid 24-hour time."""
    match = TIME_RE.match(text.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def load_timezone(name: str) -> ZoneInfo | None:
    if not name or len(name) > 64:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def _scheduled_at(run_time: str, tz: ZoneInfo, day) -> datetime:
    hour, minute = (int(part) for part in run_time.split(":"))
    return datetime.combine(day, time(hour, minute), tzinfo=tz)


def due_period(
    run_time: str,
    timezone: str,
    now: datetime,
    catchup_minutes: int,
    not_before: datetime | None = None,
) -> str | None:
    """The period key (the local date, like '2026-12-12') if the schedule is due now.

    Due means: today's run time has passed, it passed no more than `catchup_minutes` ago, and
    it is not earlier than `not_before` (when the schedule was created or changed, so a new
    schedule never fires for a time that had already passed).
    """
    tz = load_timezone(timezone)
    if tz is None or normalize_time(run_time) is None:
        return None
    local_now = now.astimezone(tz)
    scheduled = _scheduled_at(run_time, tz, local_now.date()).astimezone(UTC)
    now_utc = now.astimezone(UTC)
    if now_utc < scheduled or now_utc - scheduled > timedelta(minutes=catchup_minutes):
        return None
    if not_before is not None and scheduled < not_before:
        return None
    return local_now.date().isoformat()


def next_run(run_time: str, timezone: str, now: datetime) -> datetime | None:
    """The next time the schedule will run, in the schedule's own time zone."""
    tz = load_timezone(timezone)
    if tz is None or normalize_time(run_time) is None:
        return None
    local_now = now.astimezone(tz)
    candidate = _scheduled_at(run_time, tz, local_now.date())
    if candidate.astimezone(UTC) <= now.astimezone(UTC):
        candidate = _scheduled_at(run_time, tz, local_now.date() + timedelta(days=1))
    return candidate


def once_status(run_at: datetime, now: datetime, catchup_minutes: int) -> str:
    """For a one-time task: 'waiting', 'due' or 'missed' (too late to run, e.g. app was off)."""
    now_utc = now.astimezone(UTC)
    start = run_at.astimezone(UTC)
    if now_utc < start:
        return "waiting"
    if now_utc - start > timedelta(minutes=catchup_minutes):
        return "missed"
    return "due"
