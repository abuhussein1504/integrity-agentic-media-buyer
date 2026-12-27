import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.agent.deps import OutgoingFile
from app.db.models import ClientProfile, File, JobRun, Schedule
from app.db.repositories import saved_reports as saved_repo
from app.db.repositories import schedules as repo
from app.jobs import research_job
from app.jobs import runner as job_runner
from app.jobs.timing import DAILY, ONCE, RESEARCH
from app.security.rate_limit import web_limiter
from app.tools import research_clients as rcs
from app.tools import schedules as tools
from tests.factories import make_ctx, make_customer, make_tenant, make_user
from tests.integration.test_research_flow import LINKS, FakeWeb
from tests.integration.test_scheduled_report import (
    NOW,
    Sent,
    person,
    schedule_for,
    session_factory,
)

REPORT = "Nile Foods:\n• Opened a factory. https://nile.example/news"


class SentFiles:
    def __init__(self, fail: bool = False) -> None:
        self.files: list[tuple[int, OutgoingFile]] = []
        self.fail = fail

    async def __call__(self, chat_id: int, file: OutgoingFile) -> None:
        if self.fail:
            raise RuntimeError("telegram is down")
        self.files.append((chat_id, file))


def handler_for(text: str):
    async def handler(session, user, schedule):
        return text

    return handler


async def go(session, sent, handlers, files=None, now=NOW):
    return await job_runner.run_due_schedules(
        session_factory(session), now, sent, handlers, send_file=files
    )


async def owner_with_client(session, name="Nile Foods", **params):
    user = await person(session)
    tenant = await session.get(
        __import__("app.db.models", fromlist=["Tenant"]).Tenant, user.tenant_id
    )
    await make_customer(session, tenant, name, assigned_to=[user])
    schedule = await schedule_for(session, user, params=params)
    return user, schedule


# ---- the schedule tool ------------------------------------------------------------------


async def test_a_schedule_can_ask_for_a_word_file(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara)
    made = await tools.create_schedule(ctx, time="09:00", as_word=True)
    assert made["format"] == "Word file"
    schedule = await session.get(Schedule, __import__("uuid").UUID(made["schedule_id"]))
    assert schedule is not None and schedule.params["as_word"] is True

    plain = await tools.create_schedule(ctx, time="09:00")
    assert plain["format"] == "message" and plain["schedule_id"] != made["schedule_id"]
    again = await tools.create_schedule(ctx, time="09:00", as_word=True)
    assert again["already_exists"] is True

    once = await tools.create_schedule(ctx, job_type="one_time_report", in_minutes=5, as_word=True)
    assert once["format"] == "Word file"
    listed = (await tools.list_schedules(ctx))["schedules"]
    assert sorted(item["format"] for item in listed) == ["Word file", "Word file", "message"]


# ---- the runner: Word files and saved texts ----------------------------------------------


async def test_a_word_schedule_sends_the_file_and_saves_the_text(session):
    user, _ = await owner_with_client(session, as_word=True)
    sent, files = Sent(), SentFiles()
    [outcome] = await go(session, sent, {DAILY: handler_for(REPORT)}, files)
    assert outcome.status == "done"
    assert sent.messages == []
    [(chat_id, file)] = files.files
    assert chat_id == 111 and file.filename.startswith("client-report_nile-foods_")
    assert Path(file.path).is_file()
    assert (await session.execute(select(File))).scalar_one().owner_user_id == user.id
    saved = await saved_repo.latest_report(session, user, "report", "Nile Foods")
    assert saved is not None and saved.text == REPORT


async def test_a_word_schedule_falls_back_to_the_text_when_the_file_fails(session, caplog):
    user, _ = await owner_with_client(session, as_word=True)
    sent = Sent()
    with caplog.at_level(logging.ERROR):
        [outcome] = await go(session, sent, {DAILY: handler_for(REPORT)}, SentFiles(fail=True))
    assert outcome.status == "done"
    assert sent.messages[0][1] == job_runner.WORD_FAILED + REPORT
    assert "could not send the Word file" in caplog.text
    assert (await saved_repo.latest_report(session, user)) is not None


async def test_a_word_schedule_without_a_file_sender_sends_text(session):
    await owner_with_client(session, as_word=True)
    sent = Sent()
    await go(session, sent, {DAILY: handler_for(REPORT)}, files=None)
    assert sent.messages[0][1].startswith(job_runner.WORD_FAILED)


async def test_nothing_new_is_sent_as_text_and_not_saved(session):
    user, _ = await owner_with_client(session, as_word=True)
    sent, files = Sent(), SentFiles()
    await go(session, sent, {DAILY: handler_for("Nothing new since your last report.")}, files)
    assert sent.messages[0][1] == "Nothing new since your last report.\n\n" + job_runner.NO_WORD
    assert files.files == [] and await saved_repo.latest_report(session, user) is None


async def test_a_normal_report_is_sent_as_a_message_and_saved(session):
    user, _ = await owner_with_client(session)
    sent, files = Sent(), SentFiles()
    await go(session, sent, {DAILY: handler_for(REPORT)}, files)
    assert sent.messages == [(111, REPORT)] and files.files == []
    saved = await saved_repo.latest_report(session, user)
    assert saved is not None and saved.client_names == ["Nile Foods"]


async def test_a_failure_to_save_the_text_does_not_lose_the_report(session, monkeypatch, caplog):
    await owner_with_client(session)

    async def broken(*args, **kwargs):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(saved_repo, "save_report", broken)
    sent = Sent()
    with caplog.at_level(logging.ERROR):
        [outcome] = await go(session, sent, {DAILY: handler_for(REPORT)})
    assert outcome.status == "done" and sent.messages == [(111, REPORT)]
    assert "could not save the report" in caplog.text


# ---- starting the background research --------------------------------------------------------


async def research_setup(session, names=("A Co", "B Co", "C Co", "D Co")):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    for name in names:
        await make_customer(session, tenant, name, web_links=LINKS, assigned_to=[sara])
    return tenant, sara


async def test_more_than_three_clients_start_a_background_job(session):
    tenant, sara = await research_setup(session)
    await make_customer(session, tenant, "Plain Co", assigned_to=[sara])
    ctx = make_ctx(session, sara)
    started = await rcs.research_clients(ctx, focus=" new ads ")
    assert started["started_in_background"] is True
    assert started["clients_queued"] == ["A Co", "B Co", "C Co", "D Co"]
    assert started["no_links_saved"] == ["Plain Co"]
    assert "Do not call this tool again" in started["note"]

    job = await repo.active_research(session, sara)
    assert job is not None and job.kind == RESEARCH and job.is_active
    assert len(job.params["pending"]) == 4 and job.params["done"] == []
    assert job.params["focus"] == "new ads" and job.params["no_links"] == ["Plain Co"]
    assert repo.run_at_of(job) is not None and repo.run_at_of(job).second == 0  # type: ignore[union-attr]
    # it is not one of the user's report schedules
    assert await repo.count_active(session, sara) == 0
    assert (await tools.list_schedules(ctx))["schedules"] == []

    again = await rcs.research_clients(ctx)
    assert again["already_running"] is True and again["clients_left"] == 4


async def test_a_background_job_is_private_to_its_owner(session):
    tenant, sara = await research_setup(session)
    other = await make_user(session, tenant)
    await rcs.research_clients(make_ctx(session, sara))
    assert await repo.active_research(session, other) is None


# ---- the research job itself ------------------------------------------------------------------


async def make_job(session, user, names, **extra) -> Schedule:
    from sqlalchemy import select as sel

    from app.db.models import Customer

    ids = [
        str(c.id)
        for c in (
            await session.execute(
                sel(Customer).where(Customer.name.in_(names)).order_by(Customer.name)
            )
        ).scalars()
    ]
    params = {
        "run_at": (NOW - timedelta(minutes=1)).isoformat(),
        "pending": ids,
        "done": [],
        "no_links": [],
        "focus": None,
        "attempt": 0,
        **extra,
    }
    schedule, _ = await repo.create_schedule(session, user, RESEARCH, "07:04", "UTC", params)
    return schedule


async def test_the_job_researches_everyone_and_reports_at_the_end(session, monkeypatch):
    tenant, sara = await research_setup(session, ("A Co", "B Co"))
    FakeWeb(monkeypatch)
    schedule = await make_job(session, sara, ["A Co", "B Co"], no_links=["Plain Co"])
    result = await research_job.run_research_job(session, sara, schedule)
    assert result.text.startswith("Research finished for your clients.")
    assert "• A Co: 1 new update saved" in result.text
    assert "• B Co: 1 new update saved" in result.text
    assert "Not researched (no website or social link saved): Plain Co." in result.text
    assert "brief for all my clients" in result.text
    assert schedule.params["pending"] == [] and schedule.params["attempt"] == 1
    assert len((await session.execute(select(ClientProfile))).scalars().all()) == 2
    assert tenant.id


async def test_the_job_waits_when_the_hourly_limit_is_used_up(session, monkeypatch):
    _, sara = await research_setup(session, ("A Co", "B Co"))
    FakeWeb(monkeypatch)
    schedule = await make_job(session, sara, ["A Co", "B Co"])
    for _ in range(26):  # a client needs 5 calls; only 4 are left
        web_limiter.allow(str(sara.id))
    result = await research_job.run_research_job(session, sara, schedule)
    assert result.text == ""
    assert len(schedule.params["pending"]) == 2 and schedule.params["done"] == []
    assert schedule.params["attempt"] == 1
    later = repo.run_at_of(schedule)
    assert later is not None and timedelta(minutes=19) < later - datetime.now(UTC) < timedelta(
        minutes=21
    )


async def test_progress_survives_a_later_failure(session, monkeypatch):
    _, sara = await research_setup(session, ("A Co", "B Co"))
    FakeWeb(monkeypatch)
    schedule = await make_job(session, sara, ["A Co", "B Co"])
    real = research_job.research_customer
    calls: list[str] = []

    async def second_one_breaks(deps, customer, focus):
        calls.append(customer.name)
        if len(calls) == 2:
            raise RuntimeError("boom")
        return await real(deps, customer, focus)

    monkeypatch.setattr(research_job, "research_customer", second_one_breaks)
    try:
        await research_job.run_research_job(session, sara, schedule)
    except RuntimeError:
        pass
    assert [d["name"] for d in schedule.params["done"]] == ["A Co"]
    assert len(schedule.params["pending"]) == 1


async def test_clients_that_disappeared_are_skipped(session, monkeypatch):
    tenant, sara = await research_setup(session, ("A Co",))
    FakeWeb(monkeypatch)
    hidden = await make_customer(session, tenant, "Hidden Co", web_links=LINKS, assigned_to=[])
    schedule = await make_job(session, sara, ["A Co"])
    schedule.params = {
        **schedule.params,
        "pending": [str(hidden.id), "not-an-id", *schedule.params["pending"]],
    }
    result = await research_job.run_research_job(session, sara, schedule)
    assert [d["name"] for d in schedule.params["done"]] == ["A Co"]
    assert "Hidden" not in result.text

    empty = await make_job(session, sara, [], pending=[str(hidden.id)], run_at=NOW.isoformat())
    nothing = await research_job.run_research_job(session, sara, empty)
    assert "none of the clients was available" in nothing.text


def test_summary_wording_for_one_update_and_none():
    text = research_job.summary_text(
        {"done": [{"name": "A", "saved": 1}, {"name": "B", "saved": 0}, {"name": "C", "saved": 3}]}
    )
    assert "• A: 1 new update saved" in text and "• B: nothing new found" in text
    assert "• C: 3 new updates saved" in text and "Not researched" not in text


# ---- the job inside the scheduler ---------------------------------------------------------------


async def test_the_job_keeps_coming_back_until_every_client_is_done(session, monkeypatch):
    _, sara = await research_setup(session, ("A Co", "B Co"))
    user = await person(
        session,
        await session.get(__import__("app.db.models", fromlist=["Tenant"]).Tenant, sara.tenant_id),
    )
    # give the owner a telegram id and clients
    from app.db.models import Customer

    for customer in (await session.execute(select(Customer))).scalars():
        from app.db.models import CustomerAccess

        session.add(CustomerAccess(user_id=user.id, customer_id=customer.id))
    await session.flush()
    FakeWeb(monkeypatch)
    schedule = await make_job(session, user, ["A Co", "B Co"])
    for _ in range(26):
        web_limiter.allow(str(user.id))

    sent = Sent()
    [first] = await go(session, sent, None, now=NOW)
    assert first.status == "done" and sent.messages == []  # no message while it is still waiting
    assert schedule.is_active and schedule.params["attempt"] == 1
    runs = [r.period_key for r in (await session.execute(select(JobRun))).scalars()]
    assert runs == ["research-0"]

    assert repo.run_at_of(schedule) > datetime.now(UTC)  # type: ignore[operator]  # it asked for a later try
    schedule.params = {**schedule.params, "run_at": (NOW + timedelta(minutes=20)).isoformat()}
    web_limiter._events.clear()  # an hour later the limit is free again
    [second] = await go(session, sent, None, now=NOW + timedelta(minutes=25))
    assert second.status == "done"
    assert sent.messages[0][1].startswith("Research finished for your clients.")
    assert not schedule.is_active
    assert sorted(r.period_key for r in (await session.execute(select(JobRun))).scalars()) == [
        "research-0",
        "research-1",
    ]


async def test_a_research_job_that_started_far_too_late_is_dropped(session):
    _, sara = await research_setup(session, ("A Co",))
    user = await person(
        session,
        await session.get(__import__("app.db.models", fromlist=["Tenant"]).Tenant, sara.tenant_id),
    )
    old = await make_job(session, user, [], run_at=(NOW - timedelta(hours=7)).isoformat())
    broken = await make_job(session, user, [], run_at=None)
    broken.params = {k: v for k, v in broken.params.items() if k != "run_at"}
    sent = Sent()
    assert await go(session, sent, None) == []
    assert not old.is_active and not broken.is_active and sent.messages == []


async def test_a_failed_research_job_tells_the_owner_and_stops(session):
    user = await person(session)
    job = await make_job(session, user, [])

    async def broken(session, user, schedule):
        raise RuntimeError("secret detail")

    sent = Sent()
    [outcome] = await go(session, sent, {RESEARCH: broken})
    assert outcome.status == "failed"
    assert sent.messages == [(111, job_runner.RESEARCH_FAILED)]
    assert "secret detail" not in sent.messages[0][1] and not job.is_active


async def test_research_jobs_are_not_prepared_ahead(session):
    user = await person(session)
    job = await make_job(session, user, [], run_at=(NOW + timedelta(minutes=2)).isoformat())

    async def never(session, user, schedule):
        raise AssertionError("must not run")

    outcomes = await job_runner.prepare_upcoming(session_factory(session), NOW, {RESEARCH: never})
    assert outcomes == [] and job.is_active


async def test_default_handlers_include_the_research_job():
    assert job_runner.HANDLERS[RESEARCH] is research_job.run_research_job
    assert job_runner.HANDLERS[ONCE] is job_runner.HANDLERS[DAILY]


def test_unused_names_for_linting():
    assert Any
