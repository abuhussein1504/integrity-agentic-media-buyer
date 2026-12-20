"""Reading news pages of a client's website, and showing only what is new."""

import httpx
import pytest
from sqlalchemy import select

from app.db.models import AuditLog, FindingDelivery, ResearchFinding
from app.db.repositories import research as repo
from app.integrations import web_fetch
from app.integrations.web_fetch import FetchedPage, FetchError, fetch_page
from app.security.rate_limit import web_limiter
from app.tools import recent_findings as rf_tool
from app.tools import research_client as rc
from tests.factories import make_ctx, make_customer, make_tenant, make_user
from tests.helpers import mock_httpx
from tests.integration.test_research_flow import FakeWeb

HOME = "https://nile.example/home"


def home_with(links):
    return FetchedPage(HOME, "Nile Foods", "Home page of Nile Foods. " * 10, False, links)


class PagesWeb(FakeWeb):
    """Different text for each page address."""

    def __init__(self, monkeypatch, pages, **kwargs):
        super().__init__(monkeypatch, **kwargs)
        self.pages = pages

    async def fetch_page(self, url):
        self.fetched.append(url)
        item = self.pages[url]
        if isinstance(item, BaseException):
            raise item
        return item


async def setup(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(
        session, tenant, "Nile Foods", web_links={"website": "https://www.nile.example/home"},
        assigned_to=[sara],
    )
    return sara, customer


def fetched(url, text):
    return FetchedPage(url, "T", text, False)


async def test_news_pages_on_the_home_page_are_read_too(session, monkeypatch):
    sara, _customer = await setup(session)
    links = [
        ("https://nile.example/news/launch", "Our new launch"),
        ("https://nile.example/about", "About us"),  # not a news page
        ("https://other.example/news", "News"),  # another website
        ("https://nile.example/team", "Press room"),  # the link text says press
        ("https://nile.example/blog", "Blog"),
        ("https://nile.example/home", "News"),  # the page itself
        ("https://nile.example/news/four", "More news"),  # more than 3 are ignored
        ("https://nile.example/news/launch", "Our new launch"),  # duplicate
    ]
    pages = {
        "https://www.nile.example/home": home_with(links),
        "https://nile.example/news/launch": fetched("https://nile.example/news/launch", "Launch " * 40),
        "https://nile.example/team": fetched("https://nile.example/team", "Press " * 40),
        "https://nile.example/blog": fetched("https://nile.example/blog", "Blog " * 40),
    }
    web = PagesWeb(monkeypatch, pages)
    result = await rc.research_client(make_ctx(session, sara), "Nile Foods")
    assert web.fetched[0] == "https://www.nile.example/home" or web.fetched[0] == HOME
    assert sorted(web.fetched[1:]) == sorted(
        ["https://nile.example/news/launch", "https://nile.example/team", "https://nile.example/blog"]
    )
    urls = {s["url"] for s in result["sources"]}
    assert "https://nile.example/blog" in urls and "https://other.example/news" not in urls
    page_texts = [s["text"] for s in result["sources"] if s["kind"] == "client_website_page"]
    assert len(page_texts) == 4 and max(len(t) for t in page_texts) <= 2000
    rows = (await session.execute(select(ResearchFinding))).scalars().all()
    assert {r.source_url for r in rows} >= {"https://nile.example/blog"}


async def test_a_news_page_that_cannot_be_read_is_skipped(session, monkeypatch):
    sara, _ = await setup(session)
    pages = {
        "https://www.nile.example/home": home_with(
            [("https://nile.example/news/a", "News"), ("https://nile.example/news/b", "News")]
        ),
        "https://nile.example/news/a": FetchError("broken"),
        "https://nile.example/news/b": fetched("https://nile.example/news/b", "Good " * 30),
    }
    PagesWeb(monkeypatch, pages)
    result = await rc.research_client(make_ctx(session, sara), "Nile Foods")
    kinds = [s["url"] for s in result["sources"] if s["kind"] == "client_website_page"]
    assert "https://nile.example/news/b" in kinds and "https://nile.example/news/a" not in kinds
    assert result["problems"] == []


async def test_extra_pages_respect_the_hourly_web_limit(session, monkeypatch):
    sara, _ = await setup(session)
    pages = {
        "https://www.nile.example/home": home_with([("https://nile.example/news/a", "News")]),
        "https://nile.example/news/a": fetched("https://nile.example/news/a", "A " * 50),
    }
    web = PagesWeb(monkeypatch, pages)
    for _ in range(27):  # the research itself needs 3 calls; leave none for extra pages
        web_limiter.allow(str(sara.id))
    result = await rc.research_client(make_ctx(session, sara), "Nile Foods")
    assert "error" not in result
    assert web.fetched == ["https://www.nile.example/home"]


async def test_second_research_saves_only_what_changed(session, monkeypatch):
    sara, _customer = await setup(session)
    web = PagesWeb(monkeypatch, {"https://www.nile.example/home": home_with([])})
    first = await rc.research_client(make_ctx(session, sara), "Nile Foods")
    assert first["new_findings_saved"] == 1
    again = await rc.research_client(make_ctx(session, sara), "Nile Foods")
    assert again["new_findings_saved"] == 0  # the page did not change

    web.pages["https://www.nile.example/home"] = FetchedPage(
        HOME, "Nile Foods", "We just opened a second factory. " * 10, False
    )
    changed = await rc.research_client(make_ctx(session, sara), "Nile Foods")
    assert changed["new_findings_saved"] == 1
    assert len((await session.execute(select(ResearchFinding))).scalars().all()) == 2


async def test_recent_findings_only_new_marks_what_it_returned(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await repo.add_finding(session, sara, "T1", "S1", "https://a.com/1", None, customer.id)
    ctx = make_ctx(session, sara)

    plain = await rf_tool.recent_findings(ctx)
    assert plain["count"] == 1  # a normal read marks nothing
    first = await rf_tool.recent_findings(ctx, only_new=True)
    assert first["count"] == 1
    second = await rf_tool.recent_findings(ctx, only_new=True)
    assert second["count"] == 0
    assert (await rf_tool.recent_findings(ctx))["count"] == 1  # still readable normally

    await repo.add_finding(session, sara, "T2", "S2", "https://a.com/2", None, customer.id)
    third = await rf_tool.recent_findings(ctx, only_new=True)
    assert [f["topic"] for f in third["findings"]] == ["T2"]
    marks = (await session.execute(select(FindingDelivery))).scalars().all()
    assert len(marks) == 2
    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "tool.recent_findings"))
    ).scalars().all()
    assert any((a.details or {}).get("only_new") for a in audit)


async def test_unknown_user_marks_are_not_shared(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    assert await repo.recent_findings(session, sara, only_new=True) == []


# ---- repository: unchanged pages and only-new ---------------------------------------------


async def save(session, user, customer, url="https://a.com/1", topic="Topic", age_hours=0):
    from datetime import UTC, datetime, timedelta

    finding = await repo.add_finding(session, user, topic, "Summary", url, "Title", customer.id)
    finding.created_at = datetime.now(UTC) - timedelta(hours=age_hours)
    await session.flush()
    return finding


async def test_finding_unchanged_compares_with_the_newest_saved_text(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await save(session, sara, customer, "https://a.com/page")
    same = "  summary \n"  # spacing and capital letters do not count as a change
    assert await repo.finding_unchanged(session, sara, customer.id, "https://a.com/page", same)
    assert not await repo.finding_unchanged(
        session, sara, customer.id, "https://a.com/page", "Something new"
    )
    assert not await repo.finding_unchanged(session, sara, customer.id, "https://a.com/other", "Summary")


async def test_finding_unchanged_looks_only_at_the_newest_one(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await save(session, sara, customer, "https://a.com/page", age_hours=48)  # text "Summary"
    newer = await repo.add_finding(
        session, sara, "T", "Changed text", "https://a.com/page", None, customer.id
    )
    assert newer.id
    # the page went back to the old text: that is a change compared with the newest one
    assert not await repo.finding_unchanged(session, sara, customer.id, "https://a.com/page", "Summary")


async def test_finding_unchanged_is_per_client_and_company(session):
    tenant, other = await make_tenant(session), await make_tenant(session)
    sara = await make_user(session, tenant)
    stranger = await make_user(session, other)
    first = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    second = await make_customer(session, tenant, "Cairo Fitness", assigned_to=[sara])
    await save(session, sara, first, "https://a.com/1")
    assert not await repo.finding_unchanged(session, sara, second.id, "https://a.com/1", "Summary")
    assert not await repo.finding_unchanged(session, stranger, first.id, "https://a.com/1", "Summary")


async def test_only_new_leaves_out_what_the_user_was_already_shown(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    omar = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara, omar])
    first = await save(session, sara, customer, "https://a.com/1")
    second = await save(session, sara, customer, "https://a.com/2")

    rows = await repo.recent_findings(session, sara, only_new=True)
    assert {f.id for f, _ in rows} == {first.id, second.id}
    await repo.mark_delivered(session, sara, [first.id])
    await repo.mark_delivered(session, sara, [first.id])  # marking twice is fine
    await repo.mark_delivered(session, sara, [])
    assert [f.id for f, _ in await repo.recent_findings(session, sara, only_new=True)] == [second.id]
    # it is per person, and the normal list is not filtered
    assert len(await repo.recent_findings(session, omar, only_new=True)) == 2
    assert len(await repo.recent_findings(session, sara)) == 2



# ---- word files are refused in runs that cannot send them -----------------------------------


async def test_no_file_is_made_in_a_run_that_cannot_send_files(session):
    from app.tools import reports

    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    ctx = make_ctx(session, sara, allow_files=False)
    result = await reports.build_report(ctx, "brief", ["Nile"], "Title", [])
    assert result == {"error": reports.NO_FILES}
    assert ctx.deps.outbox == []


# ---- links of a fetched page ---------------------------------------------------------------


@pytest.fixture
def no_dns(monkeypatch):
    async def allow(url: str) -> str:
        return url

    monkeypatch.setattr(web_fetch, "check_url", allow)


def page(body, content_type="text/html; charset=utf-8"):
    return lambda request: httpx.Response(
        200, content=body.encode(), headers={"content-type": content_type}
    )


async def test_links_of_the_page_are_returned_as_absolute_addresses(monkeypatch, no_dns):
    html = (
        "<html><body><p>" + "Some text about a factory in Giza. " * 10 + "</p>"
        '<a href="/news/one">Latest <b>news</b></a>'
        '<a href="https://other.example/x">Other</a>'
        '<a href="/news/one">Duplicate</a>'
        '<a href="mailto:a@b.com">Mail</a>'
        '<a href="#top">Top</a>'
        '<a href="javascript:void(0)">Script</a>'
        "</body></html>"
    )
    mock_httpx(monkeypatch, page(html))
    result = await fetch_page("https://example.com/home")
    assert result.links == [
        ("https://example.com/news/one", "Latest news"),
        ("https://other.example/x", "Other"),
    ]


async def test_plain_text_pages_have_no_links(monkeypatch, no_dns):
    mock_httpx(monkeypatch, page('text <a href="/x">x</a>', "text/plain"))
    assert (await fetch_page("https://example.com/a.txt")).links == []


def test_only_the_first_links_are_kept():
    from app.integrations.web_fetch import MAX_LINKS, _links

    html = "".join(f'<a href="/p{i}">p{i}</a>' for i in range(MAX_LINKS + 50))
    assert len(_links(html, "https://example.com/")) == MAX_LINKS
