import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select

from app.db.models import AuditLog, JobRun, Schedule
from app.db.repositories import schedules as repo
from app.tools import schedules as tools
from app.tools.resolve import NOT_FOUND as NOT_FOUND_CLIENT
from tests.factories import make_ctx, make_customer, make_tenant, make_user


async def test_a_user_can_have_many_schedules_and_exact_duplicates_are_not_repeated(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    first, created = await repo.create_schedule(session, sara, "daily_report", "09:00", "UTC", {})
    second, created_second = await repo.create_schedule(
        session, sara, "daily_report", "10:30", "UTC", {}
    )
    same, created_same = await repo.create_schedule(
        session, sara, "daily_report", "09:00", "UTC", {}
    )
    with_client, created_client = await repo.create_schedule(
        session, sara, "daily_report", "09:00", "UTC", {"client_ids": ["abc"]}
    )
    assert (created, created_second, created_same, created_client) == (True, True, False, True)
    assert same.id == first.id and len({first.id, second.id, with_client.id}) == 3
    assert await repo.count_active(session, sara) == 3


async def test_one_time_schedules_differ_by_their_moment(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    a, _ = await repo.create_schedule(
        session, sara, "one_time_report", "09:00", "UTC", {"run_at": "x"}
    )
    b, created = await repo.create_schedule(
        session, sara, "one_time_report", "09:00", "UTC", {"run_at": "y"}
    )
    assert created and a.id != b.id
    assert repo.run_at_of(a) is None  # "x" is not a date


async def test_not_before_handles_missing_or_broken_values(session):
    assert repo.not_before_of(Schedule(params={})) is None
    assert repo.not_before_of(Schedule(params={"not_before": "garbage"})) is None
    assert repo.not_before_of(Schedule(params=None)) is None
    assert repo.run_at_of(Schedule(params={"run_at": "2026-12-12T07:00:00+00:00"})) is not None


async def test_list_shows_own_active_schedules_with_last_run(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    other = await make_user(session, tenant)
    mine, _ = await repo.create_schedule(session, sara, "daily_report", "09:00", "UTC", {})
    stopped, _ = await repo.create_schedule(session, sara, "daily_report", "10:00", "UTC", {})
    await repo.create_schedule(session, other, "daily_report", "08:00", "UTC", {})
    await repo.stop_user_schedule(session, sara, stopped.id)
    await repo.claim_run(session, mine.id, "2026-12-11")
    await repo.claim_run(session, mine.id, "2026-12-12")
    rows = await repo.list_user_schedules(session, sara)
    assert [(s.id, run.period_key if run else None) for s, run in rows] == [(mine.id, "2026-12-12")]


async def test_claim_run_gives_each_period_only_once(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    schedule, _ = await repo.create_schedule(session, sara, "daily_report", "09:00", "UTC", {})
    first = await repo.claim_run(session, schedule.id, "2026-12-12")
    second = await repo.claim_run(session, schedule.id, "2026-12-12")
    assert first is not None and second is None
    assert await repo.claim_run(session, schedule.id, "2026-12-13") is not None


async def test_finish_and_stale_runs(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    schedule, _ = await repo.create_schedule(session, sara, "daily_report", "09:00", "UTC", {})
    run_id = await repo.claim_run(session, schedule.id, "2026-12-12")
    old_id = await repo.claim_run(session, schedule.id, "2026-12-11")
    assert run_id is not None and old_id is not None
    await session.flush()
    await repo.finish_run(session, run_id, "done")
    # nothing is stale yet
    assert await repo.fail_stale_runs(session, datetime.now(UTC) - timedelta(hours=1)) == 0
    # everything still 'running' that started before the cutoff is marked failed
    assert await repo.fail_stale_runs(session, datetime.now(UTC) + timedelta(hours=1)) == 1
    runs = {r.id: r for r in (await session.execute(select(JobRun))).scalars()}
    await session.refresh(runs[run_id])
    await session.refresh(runs[old_id])
    assert runs[run_id].status == "done" and runs[run_id].finished_at is not None
    assert (
        runs[old_id].status == "failed"
        and runs[old_id].error is not None
        and "interrupted" in runs[old_id].error
    )


async def test_stop_only_own_active_schedule(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    omar = await make_user(session, tenant)
    schedule, _ = await repo.create_schedule(session, sara, "daily_report", "09:00", "UTC", {})
    assert await repo.stop_user_schedule(session, omar, schedule.id) is None
    assert schedule.is_active
    stopped = await repo.stop_user_schedule(session, sara, schedule.id)
    assert stopped is not None and not stopped.is_active
    assert await repo.stop_user_schedule(session, sara, schedule.id) is None  # already stopped
    assert await repo.stop_user_schedule(session, sara, uuid.uuid4()) is None


async def test_tenant_is_checked_when_stopping(session):
    t1, t2 = await make_tenant(session), await make_tenant(session)
    sara = await make_user(session, t1)
    schedule, _ = await repo.create_schedule(session, sara, "daily_report", "09:00", "UTC", {})
    stranger = sara.__class__(**{**sara.__dict__, "tenant_id": t2.id})
    assert await repo.stop_user_schedule(session, stranger, schedule.id) is None


async def test_deactivate_schedule(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    schedule, _ = await repo.create_schedule(session, sara, "daily_report", "09:00", "UTC", {})
    await repo.deactivate_schedule(session, schedule.id)
    await session.refresh(schedule)
    assert not schedule.is_active


# ---- tools ----------------------------------------------------------------------------


async def audit_actions(session):
    rows = (await session.execute(select(AuditLog.action))).scalars()
    return list(rows)


async def test_create_schedule_with_defaults(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    result = await tools.create_schedule(make_ctx(session, sara))
    assert result["created"] is True
    assert (result["time"], result["timezone"]) == ("09:00", "Africa/Cairo")
    assert result["next_run"]
    assert "tool.create_schedule" in await audit_actions(session)


async def test_several_daily_reports_can_exist_side_by_side(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara)
    first = await tools.create_schedule(ctx, time="8:15", timezone="UTC")
    second = await tools.create_schedule(ctx, time="17:30")
    again = await tools.create_schedule(ctx, time="8:15", timezone="UTC")
    assert first["schedule_id"] != second["schedule_id"]
    assert first["time"] == "08:15" and second["time"] == "17:30"
    assert again["already_exists"] is True and again["schedule_id"] == first["schedule_id"]
    assert len((await tools.list_schedules(ctx))["schedules"]) == 2


async def test_report_about_one_client_is_stored_with_that_client(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    nile = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await make_customer(session, tenant, "Hidden Co", assigned_to=[])
    ctx = make_ctx(session, sara)
    made = await tools.create_schedule(ctx, time="09:00", clients=["nile"])
    assert made["client"] == "Nile Foods"
    schedule = (await session.execute(select(Schedule))).scalar_one()
    assert schedule.params["client_ids"] == [str(nile.id)]
    assert schedule.params["client_names"] == ["Nile Foods"]
    # general and client reports can share the same time
    general = await tools.create_schedule(ctx, time="09:00")
    assert general["client"] == "all clients" and general["schedule_id"] != made["schedule_id"]
    listed = (await tools.list_schedules(ctx))["schedules"]
    assert sorted(item["client"] for item in listed) == ["Nile Foods", "all clients"]
    # a client the user cannot see looks like a missing one
    assert (await tools.create_schedule(ctx, clients=["Hidden Co"]))["error"] == NOT_FOUND_CLIENT
    assert (await tools.create_schedule(ctx, clients=["Nothing"]))["error"] == NOT_FOUND_CLIENT


async def test_one_time_report_in_minutes_and_at_a_time(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara)
    soon = await tools.create_schedule(ctx, job_type="one_time_report", in_minutes=2)
    schedule = await session.get(Schedule, uuid.UUID(soon["schedule_id"]))
    assert schedule is not None
    run_at = repo.run_at_of(schedule)
    assert run_at is not None
    delta = run_at - datetime.now(UTC)
    assert timedelta(minutes=1) < delta <= timedelta(minutes=3)
    assert run_at.second == 0 and run_at.microsecond == 0  # whole minutes: sent on the dot
    assert soon["next_run"] and soon["job_type"] == "one_time_report"

    later = await tools.create_schedule(ctx, job_type="one_time_report", time="17:30")
    assert later["time"] == "17:30" and later["next_run"].endswith(("+02:00", "+03:00"))
    listed = (await tools.list_schedules(ctx))["schedules"]
    assert all("runs_at" in item for item in listed)


async def test_one_time_report_needs_exactly_one_of_minutes_or_time(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara)
    once: Literal["one_time_report"] = "one_time_report"
    assert "error" in await tools.create_schedule(ctx, job_type=once)
    assert "error" in await tools.create_schedule(ctx, job_type=once, in_minutes=5, time="10:00")
    assert "error" in await tools.create_schedule(ctx, job_type=once, in_minutes=0)
    assert "error" in await tools.create_schedule(ctx, job_type=once, in_minutes=10081)
    assert "error" in await tools.create_schedule(ctx, job_type=once, time="99:00")
    assert (await session.execute(select(Schedule))).first() is None
    # "in 5 minutes" with the wrong job type is fixed by code, never shown as an error
    made = await tools.create_schedule(ctx, in_minutes=5)
    assert made["created"] and made["job_type"] == "one_time_report"


async def test_a_user_cannot_have_more_than_the_limit(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara)
    for minute in range(repo.MAX_ACTIVE_PER_USER):
        assert "error" not in await tools.create_schedule(ctx, time=f"10:{minute:02d}")
    assert (await tools.create_schedule(ctx, time="12:00"))["error"] == tools.TOO_MANY
    # stopping one makes room
    listed = (await tools.list_schedules(ctx))["schedules"]
    await tools.stop_schedule(ctx, listed[0]["schedule_id"])
    assert "error" not in await tools.create_schedule(ctx, time="12:00")


async def test_create_schedule_rejects_bad_time_and_zone(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara)
    assert "error" in await tools.create_schedule(ctx, time="25:00")
    assert "error" in await tools.create_schedule(ctx, timezone="Mars/Base")
    assert (await session.execute(select(Schedule))).first() is None


async def test_list_and_stop_tools(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara)
    created = await tools.create_schedule(ctx)
    listed = await tools.list_schedules(ctx)
    assert [s["schedule_id"] for s in listed["schedules"]] == [created["schedule_id"]]
    assert listed["schedules"][0]["last_run"] is None

    stopped = await tools.stop_schedule(ctx, created["schedule_id"])
    assert stopped["stopped"] is True
    assert (await tools.list_schedules(ctx))["schedules"] == []  # stopped ones are not listed
    actions = await audit_actions(session)
    assert "tool.stop_schedule" in actions and "tool.list_schedules" in actions


async def test_list_shows_last_run_status(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara)
    created = await tools.create_schedule(ctx)
    await repo.claim_run(session, uuid.UUID(created["schedule_id"]), "2026-12-12")
    last = (await tools.list_schedules(ctx))["schedules"][0]["last_run"]
    assert last == {"day": "2026-12-12", "status": "running"}


async def test_stop_gives_the_same_answer_for_missing_and_other_peoples_schedules(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    omar = await make_user(session, tenant, role="general_manager")
    theirs = await tools.create_schedule(make_ctx(session, sara))
    other = await tools.stop_schedule(make_ctx(session, omar), theirs["schedule_id"])
    missing = await tools.stop_schedule(make_ctx(session, omar), str(uuid.uuid4()))
    garbage = await tools.stop_schedule(make_ctx(session, omar), "not-an-id")
    assert other == missing == garbage == {"error": tools.NOT_FOUND}
    # even a manager cannot list or stop other people's schedules
    assert (await tools.list_schedules(make_ctx(session, omar)))["schedules"] == []
    schedule = (await session.execute(select(Schedule))).scalar_one()
    assert schedule.is_active


async def test_all_roles_can_use_the_schedule_tools():
    from app.agent.personas import load_role

    for role in ("account_manager", "campaign_manager", "general_manager", "admin"):
        assert {"create_schedule", "list_schedules", "stop_schedule"} <= set(load_role(role).tools)


async def test_current_user_and_telegram_id_helpers(session):
    from app.db.models import UserIdentity
    from app.db.repositories import users as users_repo

    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    gone = await make_user(session, tenant, active=False)
    assert await users_repo.get_telegram_id(session, sara.id) is None
    session.add(UserIdentity(user_id=sara.id, provider="telegram", external_id="not-a-number"))
    await session.flush()
    assert await users_repo.get_telegram_id(session, sara.id) is None
    found = await users_repo.get_current_user_by_id(session, sara.id)
    assert found is not None and found.id == sara.id
    assert await users_repo.get_current_user_by_id(session, gone.id) is None
    assert await users_repo.get_current_user_by_id(session, uuid.uuid4()) is None


# ---- time zone: saved preference, default, never asked ----------------------------------


async def test_the_default_time_zone_is_cairo(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    made = await tools.create_schedule(make_ctx(session, sara), time="09:00")
    assert made["timezone"] == "Africa/Cairo"
    assert made["next_run"].endswith(("+02:00", "+03:00"))  # Cairo, with or without summer time


async def test_the_saved_time_zone_of_the_user_is_used(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara, memories={"timezone": "Use time zone Asia/Dubai"})
    made = await tools.create_schedule(ctx, time="09:00")
    assert made["timezone"] == "Asia/Dubai" and made["next_run"].endswith("+04:00")
    # a time zone named right now wins over the saved one
    now_named = await tools.create_schedule(ctx, time="10:00", timezone="UTC")
    assert now_named["timezone"] == "UTC"


async def test_a_broken_saved_time_zone_falls_back_to_the_default(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    for index, saved in enumerate(("Mars/Base", "banana", "")):
        made = await tools.create_schedule(
            make_ctx(session, sara, memories={"timezone": saved}), time=f"0{index}:10"
        )
        assert made["timezone"] == "Africa/Cairo"


def test_every_role_can_save_a_time_zone_preference():
    from app.agent.personas import load_role
    from app.memory.preferences import CATEGORY_HELP

    assert "timezone" in CATEGORY_HELP
    for role in ("account_manager", "campaign_manager", "general_manager", "admin"):
        assert "timezone" in load_role(role).memory_categories
