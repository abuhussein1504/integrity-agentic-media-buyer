"""When is a schedule due? Time zones, catch-up and 'not_before'."""

from datetime import UTC, datetime, timedelta

import pytest

from app.jobs.config import get_schedule_config
from app.jobs.timing import due_period, load_timezone, next_run, normalize_time

CAIRO = "Africa/Cairo"


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("9:00", "09:00"), ("09:05", "09:05"), (" 23:59 ", "23:59"), ("24:00", None),
     ("12:60", None), ("9", None), ("nine", None), ("", None), ("09:00:00", None)],
)
def test_normalize_time(text, expected):
    assert normalize_time(text) == expected


def test_load_timezone():
    assert load_timezone(CAIRO) is not None
    assert load_timezone("Nowhere/City") is None
    assert load_timezone("") is None
    assert load_timezone("x" * 65) is None
    assert load_timezone("../etc/passwd") is None


def test_not_due_before_the_time():
    # Cairo is UTC+2 in winter, so 09:00 Cairo is 07:00 UTC
    assert due_period("09:00", CAIRO, utc(2026, 12, 12, 6, 59), 120) is None


def test_due_at_the_time_and_during_catch_up():
    assert due_period("09:00", CAIRO, utc(2026, 12, 12, 7, 0), 120) == "2026-12-12"
    assert due_period("09:00", CAIRO, utc(2026, 12, 12, 8, 59), 120) == "2026-12-12"
    assert due_period("09:00", CAIRO, utc(2026, 12, 12, 9, 0), 120) == "2026-12-12"


def test_not_due_after_the_catch_up_window():
    assert due_period("09:00", CAIRO, utc(2026, 12, 12, 9, 1), 120) is None


def test_period_is_the_local_date_not_the_utc_date():
    # 00:30 Cairo on the 13th is still the 12th in UTC
    assert due_period("00:15", CAIRO, utc(2026, 12, 12, 22, 30), 120) == "2026-12-13"


def test_summer_time_moves_the_utc_time():
    # Cairo is UTC+3 in summer (DST is used again): 09:00 local = 06:00 UTC
    assert due_period("09:00", CAIRO, utc(2026, 7, 1, 6, 0), 30) == "2026-07-01"
    assert due_period("09:00", CAIRO, utc(2026, 7, 1, 5, 59), 30) is None


def test_not_before_stops_a_new_schedule_from_firing_for_a_time_already_passed():
    created_at = utc(2026, 12, 12, 7, 30)  # after today's 09:00 Cairo
    assert due_period("09:00", CAIRO, utc(2026, 12, 12, 8, 0), 120, created_at) is None
    # but a schedule created before the time still fires
    earlier = utc(2026, 12, 12, 6, 0)
    assert due_period("09:00", CAIRO, utc(2026, 12, 12, 7, 5), 120, earlier) == "2026-12-12"


def test_bad_values_are_never_due():
    assert due_period("99:99", CAIRO, utc(2026, 12, 12, 7, 0), 120) is None
    assert due_period("09:00", "Bad/Zone", utc(2026, 12, 12, 7, 0), 120) is None


def test_next_run_today_and_tomorrow():
    today = next_run("09:00", CAIRO, utc(2026, 12, 12, 5, 0))
    assert today is not None and today.date().isoformat() == "2026-12-12"
    assert (today.hour, today.minute) == (9, 0)
    tomorrow = next_run("09:00", CAIRO, utc(2026, 12, 12, 8, 0))
    assert tomorrow is not None and tomorrow.date().isoformat() == "2026-12-13"
    assert tomorrow - today == timedelta(days=1)


def test_next_run_with_bad_values():
    assert next_run("bad", CAIRO, utc(2026, 12, 12)) is None
    assert next_run("09:00", "Bad/Zone", utc(2026, 12, 12)) is None


def test_schedule_config_defaults():
    config = get_schedule_config()
    assert config.timezone == "Africa/Cairo"
    assert normalize_time(config.daily_report_at) is not None
    assert config.catchup_minutes > 0
    assert config.daily_report_max_clients >= 1
    assert config.job_attempts >= 1
