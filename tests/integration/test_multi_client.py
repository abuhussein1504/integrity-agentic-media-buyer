"""Several clients: schedules, Word files, batch research, and low-quality results."""

import uuid

import pytest
from docx import Document
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import select

from app.agent import core
from app.db.models import AuditLog, File, ResearchFinding, Schedule
from app.db.repositories import schedules as repo
from app.documents.word import ReportSection
from app.integrations.search_provider import SearchResult
from app.jobs import daily_report
from app.security.rate_limit import web_limiter
from app.tools import reports
from app.tools import research_client as rc
from app.tools import research_clients as rcs
from app.tools import schedules as tools
from app.tools.research_client import is_real_update
from tests.factories import make_ctx, make_customer, make_tenant, make_user
from tests.helpers import text_reply
from tests.integration.test_research_flow import LINKS, FakeWeb
from tests.integration.test_scheduled_report import person, schedule_for, use_model

# ---- schedules about several clients -----------------------------------------------------


async def clients_setup(session, names=("Python Test Client", "PHP", "Laravel")):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customers = [
        await make_customer(session, tenant, n, web_links=LINKS, assigned_to=[sara]) for n in names
    ]
    return tenant, sara, customers


async def test_schedule_for_two_clients_keeps_both(session):
    _, sara, [python, php, laravel] = await clients_setup(session)
    ctx = make_ctx(session, sara)
    made = await tools.create_schedule(
        ctx, job_type="one_time_report", in_minutes=2, clients=["Python Test Client", "PHP"]
    )
    assert (
        made["client"] == "Python Test Client, PHP" or made["client"] == "PHP, Python Test Client"
    )
    schedule = await session.get(Schedule, uuid.UUID(made["schedule_id"]))
    assert schedule is not None
    assert sorted(repo.client_ids_of(schedule)) == sorted([str(python.id), str(php.id)])
    assert sorted(repo.client_names_of(schedule)) == ["PHP", "Python Test Client"]
    assert laravel.id


async def test_same_clients_in_another_order_are_the_same_schedule(session):
    _, sara, _ = await clients_setup(session)
    ctx = make_ctx(session, sara)
    first = await tools.create_schedule(ctx, time="09:00", clients=["PHP", "Laravel"])
    again = await tools.create_schedule(ctx, time="09:00", clients=["Laravel", "PHP", "php"])
    assert again["already_exists"] is True and again["schedule_id"] == first["schedule_id"]
    other = await tools.create_schedule(ctx, time="09:00", clients=["PHP"])
    assert other["schedule_id"] != first["schedule_id"]


async def test_schedule_client_problems(session):
    tenant, sara, _ = await clients_setup(session)
    await make_customer(session, tenant, "Nile Foods A", assigned_to=[sara])
    await make_customer(session, tenant, "Nile Foods B", assigned_to=[sara])
    ctx = make_ctx(session, sara)
    assert "error" in await tools.create_schedule(ctx, clients=["Nothing"])
    assert "matches" in await tools.create_schedule(ctx, clients=["Nile Foods"])  # ambiguous
    too_many = [f"c{i}" for i in range(tools.MAX_CLIENTS + 1)]
    assert "error" in await tools.create_schedule(ctx, clients=too_many)
    assert (await session.execute(select(Schedule))).first() is None
    blank = await tools.create_schedule(ctx, time="09:00", clients=["", "  "])
    assert blank["client"] == "all clients"


def test_old_single_client_schedules_still_work():
    old = Schedule(params={"client_id": "abc", "client_name": "Old Co"})
    assert repo.client_ids_of(old) == ["abc"] and repo.client_names_of(old) == ["Old Co"]
    assert repo.client_ids_of(Schedule(params=None)) == []
    assert repo.client_names_of(Schedule(params={})) == []


async def test_report_for_two_clients_researches_only_them_and_says_who(session, monkeypatch):
    tenant = await make_tenant(session)
    owner = await person(session, tenant)
    python = await make_customer(
        session, tenant, "Python Test Client", web_links=LINKS, assigned_to=[owner]
    )
    php = await make_customer(session, tenant, "PHP", web_links=LINKS, assigned_to=[owner])
    await make_customer(session, tenant, "Laravel", web_links=LINKS, assigned_to=[owner])
    web = FakeWeb(monkeypatch)
    schedule = await schedule_for(
        session, owner, params={"client_ids": [str(python.id), str(php.id)]}
    )
    seen = []

    def respond(messages, info):
        seen.append(str(messages))
        return text_reply("ok")

    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: FunctionModel(respond))
    await daily_report.build_daily_report(session, owner, schedule)
    assert len(web.fetched) == 2  # Laravel was not researched
    assert "about the clients PHP and Python Test Client ONLY" in seen[0]


def test_prompt_names_one_or_several_clients():
    daily = Schedule(kind="daily_report", params={})
    assert "the client X ONLY" in daily_report.make_prompt(daily, ["X"])
    assert "the clients A, B and C ONLY" in daily_report.make_prompt(daily, ["A", "B", "C"])
    assert "the clients A and B ONLY" in daily_report.make_prompt(daily, ["A", "B"])


async def test_report_skips_clients_that_were_removed_but_fails_if_none_are_left(
    session, monkeypatch
):
    tenant = await make_tenant(session)
    user = await person(session, tenant)
    kept = await make_customer(session, tenant, "Kept", web_links=LINKS, assigned_to=[user])
    hidden = await make_customer(session, tenant, "Hidden", web_links=LINKS, assigned_to=[])
    web = FakeWeb(monkeypatch)
    schedule = await schedule_for(
        session, user, params={"client_ids": [str(kept.id), str(hidden.id), "not-a-uuid"]}
    )
    use_model(monkeypatch, text_reply("report"))
    result = await daily_report.build_daily_report(session, user, schedule)
    assert result.text == "report" and len(web.fetched) == 1

    schedule_none = await schedule_for(
        session, user, run_time="10:00", params={"client_ids": [str(hidden.id)]}
    )
    with pytest.raises(daily_report.ReportFailed, match="no longer available"):
        await daily_report.build_daily_report(session, user, schedule_none)


# ---- one Word file for several clients -------------------------------------------------


def paragraphs(path):
    return [p.text for p in Document(path).paragraphs]


async def test_word_file_for_several_clients(session):
    _tenant, sara, [python, php, _] = await clients_setup(session)
    await _finding(session, sara, python, "https://py.example/news")
    await _finding(session, sara, php, "https://php.example/news")
    ctx = make_ctx(session, sara)
    sections = [
        ReportSection(heading="Python Test Client", paragraphs=["Python news"]),
        ReportSection(heading="PHP", paragraphs=["PHP news"]),
    ]
    result = await reports.build_report(
        ctx,
        "research_report",
        ["Python Test Client", "PHP"],
        "Research on two clients",
        sections,
        [
            reports.ReportSource(title="a", url="https://py.example/news"),
            reports.ReportSource(title="b", url="https://php.example/news"),
        ],
    )
    assert result["created"] is True and "2-clients" in result["filename"]
    record = (await session.execute(select(File))).scalar_one()
    assert record.customer_id is None  # a file about several clients belongs to none of them
    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "tool.build_report"))
    ).scalar_one()
    assert audit.target_id is None and sorted(audit.details["clients"]) == [
        "PHP",
        "Python Test Client",
    ]
    texts = paragraphs(ctx.deps.outbox[0].path)
    assert any("Client: " in t and "PHP" in t and "Python Test Client" in t for t in texts)
    assert "Python Test Client" in texts and "PHP" in texts  # one heading per client


async def _finding(session, user, customer, url):
    from app.db.repositories import research as repo_research

    await repo_research.add_finding(session, user, "T", "S", url, None, customer.id)


async def test_word_file_for_one_client_is_unchanged(session):
    _tenant, sara, [python, _, _] = await clients_setup(session)
    ctx = make_ctx(session, sara)
    result = await reports.build_report(
        ctx, "brief", ["Python Test Client"], "T", [ReportSection(heading="H", paragraphs=["x"])]
    )
    record = (await session.execute(select(File))).scalar_one()
    assert record.customer_id == python.id and "python-test-client" in result["filename"]


async def test_word_file_rejects_a_client_the_user_cannot_see_or_a_source_of_nobody(session):
    tenant, sara, [python, php, _] = await clients_setup(session)
    await make_customer(session, tenant, "Secret Co", assigned_to=[])
    ctx = make_ctx(session, sara)
    section = [ReportSection(heading="H", paragraphs=["x"])]
    assert (await reports.build_report(ctx, "brief", ["PHP", "Secret Co"], "T", section))[
        "error"
    ] == reports_not_found()
    many = [f"c{i}" for i in range(reports.MAX_CLIENTS + 1)]
    assert "error" in await reports.build_report(ctx, "brief", many, "T", section)
    bad = [reports.ReportSource(title="x", url="https://nobody.example/x")]
    result = await reports.build_report(
        ctx, "brief", ["PHP", "Python Test Client"], "T", section, bad
    )
    assert result["sources_not_found"] == ["https://nobody.example/x"]
    assert not ctx.deps.outbox and php.id and python.id


def reports_not_found():
    from app.tools.resolve import NOT_FOUND

    return NOT_FOUND


# ---- research_clients ---------------------------------------------------------------------


async def test_research_clients_does_a_batch_then_says_who_is_waiting(session, monkeypatch):
    _tenant, sara, customers = await clients_setup(session, ("A Co", "B Co", "C Co", "D Co"))
    web = FakeWeb(monkeypatch)
    ctx = make_ctx(session, sara)
    first = await rcs.research_clients(ctx)
    assert [r["client"] for r in first["researched"]] == ["A Co", "B Co", "C Co"]
    assert first["still_waiting"] == ["D Co"] and not first["web_limit_reached"]
    assert "never present a partial result as complete" in first["note"].lower()
    assert ctx.deps.research_customer_id is None
    assert len(web.fetched) == 3 and all("sources" not in r for r in first["researched"])

    second = await rcs.research_clients(ctx, clients=first["still_waiting"])
    assert [r["client"] for r in second["researched"]] == ["D Co"]
    assert second["still_waiting"] == []
    assert customers


async def test_research_clients_reports_clients_without_links_and_unknown_names(
    session, monkeypatch
):
    tenant, sara, _ = await clients_setup(session, ("Linked Co",))
    await make_customer(session, tenant, "Plain Co", web_links={}, assigned_to=[sara])
    FakeWeb(monkeypatch)
    result = await rcs.research_clients(
        make_ctx(session, sara),
        clients=["Linked Co", "Plain Co", "Ghost", "Linked Co"],
        focus="news",
    )
    assert [r["client"] for r in result["researched"]] == ["Linked Co"]
    assert result["no_links_saved"] == ["Plain Co"]
    assert result["not_found"][0]["asked_for"] == "Ghost"


async def test_research_clients_stops_at_the_hourly_web_limit(session, monkeypatch):
    _, sara, _ = await clients_setup(session, ("A Co", "B Co"))
    FakeWeb(monkeypatch)
    for _ in range(26):  # one client needs 5 calls; only 4 are left
        web_limiter.allow(str(sara.id))
    result = await rcs.research_clients(make_ctx(session, sara))
    assert result["researched"] == [] and result["web_limit_reached"] is True
    assert result["still_waiting"] == ["A Co", "B Co"]


async def test_research_clients_for_other_peoples_clients_finds_nothing(session, monkeypatch):
    tenant, sara, _ = await clients_setup(session, ("Mine",))
    await make_customer(session, tenant, "Theirs", web_links=LINKS, assigned_to=[])
    FakeWeb(monkeypatch)
    result = await rcs.research_clients(make_ctx(session, sara), clients=["Theirs"])
    assert result["researched"] == [] and len(result["not_found"]) == 1


async def test_every_role_can_research_many_clients():
    from app.agent.personas import load_role

    for role in ("account_manager", "campaign_manager", "general_manager", "admin"):
        assert "research_clients" in load_role(role).tools


# ---- low-quality results are dropped --------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "title", "excerpt", "expected"),
    [
        ("https://x.com/news", "Good", "A real update about a launch.", True),
        ("https://x.com/pytest-9.2.0-py3-none-any.whl", "pytest", "wheel", False),
        ("https://x.com/FILES/setup.ZIP", "Setup", "download", False),
        ("https://x.com/a", "Success stories", "Fallback page due to script issues", False),
        ("https://x.com/a", "Just a moment...", "Checking your browser", False),
        ("https://x.com/a", "Home", "Please enable JavaScript to continue", False),
        ("https://x.com/a", "Home", "x" * 400 + " captcha", True),  # only the start is checked
        ("https://x.com/a", None, None, True),
    ],
)
def test_is_real_update(url, title, excerpt, expected):
    assert (
        is_real_update({"kind": "k", "url": url, "title": title, "_excerpt": excerpt}) is expected
    )


async def test_research_drops_bad_results_and_counts_them(session, monkeypatch):
    _tenant, sara, [client] = await clients_setup(session, ("Nile Foods",))
    results: dict[tuple[str, ...] | None, list[SearchResult]] = {
        None: [
            SearchResult("pytest", "https://mirror.example/pytest-9.0.whl", "Release files"),
            SearchResult("Real news", "https://news.example/a", "They opened a factory."),
            SearchResult("Stories", "https://news.example/b", "Fallback page due to script issues"),
        ]
    }
    FakeWeb(monkeypatch, results=results)
    result = await rc.research_client(make_ctx(session, sara), "Nile Foods")
    urls = {s["url"] for s in result["sources"]}
    assert "https://news.example/a" in urls
    assert (
        "https://mirror.example/pytest-9.0.whl" not in urls and "https://news.example/b" not in urls
    )
    assert result["skipped_low_quality"] == 2
    saved = {r.source_url for r in (await session.execute(select(ResearchFinding))).scalars()}
    assert (
        "https://news.example/a" in saved and "https://mirror.example/pytest-9.0.whl" not in saved
    )
    assert client.id
