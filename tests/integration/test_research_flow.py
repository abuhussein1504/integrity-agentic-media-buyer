"""Search, read, save finding, answer with links: research_client and the agent around it."""

from typing import Any

import pytest
from sqlalchemy import select

from app.agent import core, runner
from app.db.models import AuditLog, ResearchFinding
from app.integrations.search_provider import SearchError, SearchResult
from app.integrations.web_fetch import FetchedPage, FetchError
from app.security.rate_limit import web_limiter
from app.security.url_safety import UnsafeUrl
from app.tools import research_client as rc
from app.tools.customers import NOT_FOUND
from tests.factories import make_ctx, make_customer, make_tenant, make_user
from tests.helpers import scripted_model, text_reply, tool_call


class FakeWeb:
    """Replaces the website reader and the search service used by research_client."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        page: FetchedPage | None = None,
        results: dict[tuple[str, ...] | None, list[SearchResult]] | None = None,
        page_error: BaseException | None = None,
        search_error: BaseException | None = None,
    ) -> None:
        self.searches: list[dict[str, Any]] = []
        self.fetched: list[str] = []
        self.page = page or FetchedPage(
            "https://nile.example/", "Nile Foods", "We opened a new factory in Giza. " * 30, False
        )
        self.results = results if results is not None else {}
        self.page_error = page_error
        self.search_error = search_error
        monkeypatch.setattr(rc, "fetch_page", self.fetch_page)
        monkeypatch.setattr(rc, "search", self.search)

    async def fetch_page(self, url: str) -> FetchedPage:
        self.fetched.append(url)
        if self.page_error:
            raise self.page_error
        return self.page

    async def search(
        self,
        query: str,
        max_results: int,
        include_domains: list[str] | None = None,
        time_range: str | None = None,
    ) -> list[SearchResult]:
        self.searches.append(
            {"query": query, "domains": include_domains, "time_range": time_range}
        )
        if self.search_error:
            raise self.search_error
        key = tuple(include_domains) if include_domains else None
        return self.results.get(key, [])


LINKS: dict[str, Any] = {
    "website": "https://www.nile.example/home",
    "facebook": "https://facebook.com/nilefoods",
    "instagram": "https://instagram.com/nile.foods",
}


async def setup(session, web_links: dict[str, Any] = LINKS, name: str = "Nile Foods"):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, name, web_links=web_links, assigned_to=[sara])
    return sara, customer, make_ctx(session, sara)


async def saved(session):
    return list((await session.execute(select(ResearchFinding))).scalars())


async def test_full_research_reads_the_website_and_searches_each_link(session, monkeypatch):
    sara, customer, ctx = await setup(session)
    web = FakeWeb(
        monkeypatch,
        results={
            ("nile.example",): [SearchResult("Site news", "https://nile.example/news", "Site snippet")],
            ("facebook.com",): [SearchResult("FB post", "https://facebook.com/nilefoods/1", "Post")],
            None: [SearchResult("Press", "https://press.com/nile", "General snippet")],
        },
    )

    result = await rc.research_client(ctx, "Nile Foods", focus="new campaigns")

    assert result["client"] == {"name": "Nile Foods", "client_id": customer.external_id}
    assert result["links_on_file"] == ["website", "facebook", "instagram"]
    assert web.fetched == ["https://www.nile.example/home"]
    by_domain: dict[tuple[str, ...], dict[str, Any]] = {
        tuple(s["domains"] or ()): s for s in web.searches
    }
    assert set(by_domain) == {("nile.example",), ("facebook.com",), ("instagram.com",), ()}
    assert by_domain[("nile.example",)]["time_range"] is None
    assert by_domain[("facebook.com",)]["time_range"] == "month"
    assert "nilefoods" in by_domain[("facebook.com",)]["query"]  # the page handle is searched
    assert "new campaigns" in by_domain[()]["query"]

    kinds = {s["kind"] for s in result["sources"]}
    assert kinds == {"client_website_page", "client_site_search", "facebook_search", "general_web"}
    assert not any(key.startswith("_") for s in result["sources"] for key in s)
    assert result["problems"] == []
    assert result["new_findings_saved"] == 4

    rows = await saved(session)
    assert len(rows) == 4
    assert all(r.customer_id == customer.id and r.created_by_user_id == sara.id for r in rows)
    page_row = next(r for r in rows if r.source_url == "https://nile.example/")
    assert len(page_row.summary) == 500  # an excerpt, not the whole page
    assert page_row.topic == "Nile Foods: Nile Foods"


async def test_audit_rows_point_to_the_client(session, monkeypatch):
    sara, customer, ctx = await setup(session)
    FakeWeb(monkeypatch)
    await rc.research_client(ctx, "Nile Foods")
    await session.flush()

    row = (
        await session.execute(select(AuditLog).where(AuditLog.action == "tool.research_client"))
    ).scalar_one()
    assert (row.user_id, row.target_type, row.target_id) == (sara.id, "customer", str(customer.id))
    assert row.details["links_on_file"] == ["website", "facebook", "instagram"]
    assert row.details["web_calls"] == 5
    assert ctx.deps.research_customer_id == customer.id


async def test_urls_are_remembered_so_the_model_may_save_them(session, monkeypatch):
    _, _, ctx = await setup(session)
    FakeWeb(monkeypatch, results={None: [SearchResult("Press", "https://press.com/nile/", "x")]})
    await rc.research_client(ctx, "Nile Foods")
    assert "https://press.com/nile" in ctx.deps.seen_urls
    assert "https://nile.example" in ctx.deps.seen_urls


async def test_repeating_research_does_not_duplicate_findings(session, monkeypatch):
    _, _, ctx = await setup(session)
    FakeWeb(monkeypatch)
    first = await rc.research_client(ctx, "Nile Foods")
    second = await rc.research_client(ctx, "Nile Foods")
    assert first["new_findings_saved"] == 1
    assert second["new_findings_saved"] == 0
    assert len(await saved(session)) == 1


async def test_the_same_link_from_two_sources_is_listed_once(session, monkeypatch):
    _, _, ctx = await setup(session, {"website": "https://nile.example"})
    same = SearchResult("Dup", "https://nile.example/", "dup")  # same as the page itself
    FakeWeb(monkeypatch, results={("nile.example",): [same], None: [same]})
    result = await rc.research_client(ctx, "Nile Foods")
    assert [s["url"] for s in result["sources"]] == ["https://nile.example/"]


async def test_no_saved_links_still_searches_the_general_web(session, monkeypatch):
    _, _, ctx = await setup(session, web_links={})
    web = FakeWeb(monkeypatch, results={None: [SearchResult("Press", "https://p.com/1", "s")]})
    result = await rc.research_client(ctx, "Nile Foods")
    assert result["links_on_file"] == "none"
    assert "No website or social page is saved for this client." in result["problems"]
    assert web.fetched == [] and len(web.searches) == 1
    assert [s["kind"] for s in result["sources"]] == ["general_web"]


async def test_empty_link_values_are_ignored(session, monkeypatch):
    _, _, ctx = await setup(session, {"website": "", "facebook": None})
    web = FakeWeb(monkeypatch)
    result = await rc.research_client(ctx, "Nile Foods")
    assert result["links_on_file"] == "none"
    assert web.fetched == []


async def test_only_two_social_links_are_searched(session, monkeypatch):
    _, _, ctx = await setup(session, {"facebook": "https://facebook.com/a", "instagram": "https://instagram.com/b", "linkedin": "https://linkedin.com/c"})
    web = FakeWeb(monkeypatch)
    await rc.research_client(ctx, "Nile Foods")
    domains = [tuple(s["domains"]) for s in web.searches if s["domains"]]
    assert domains == [("facebook.com",), ("instagram.com",)]


async def test_failures_are_reported_and_the_other_sources_still_work(session, monkeypatch):
    _, _, ctx = await setup(session, {"website": "https://nile.example"})
    web = FakeWeb(monkeypatch, page_error=FetchError("the website answered with status 500"))

    async def flaky(query, max_results, include_domains=None, time_range=None):
        if include_domains:
            raise SearchError("the search limit was reached")
        return [SearchResult("Press", "https://p.com/1", "snippet")]

    monkeypatch.setattr(rc, "search", flaky)
    result = await rc.research_client(ctx, "Nile Foods")
    assert [s["kind"] for s in result["sources"]] == ["general_web"]
    assert any("could not read the client's website" in p for p in result["problems"])
    assert any("client_site_search did not work" in p for p in result["problems"])
    assert web.fetched


async def test_blocked_website_link_is_a_problem_not_a_crash(session, monkeypatch):
    _, _, ctx = await setup(session, {"website": "http://localhost/admin"})
    FakeWeb(monkeypatch, page_error=UnsafeUrl("Blocked hostname: 'localhost'"))
    result = await rc.research_client(ctx, "Nile Foods")
    assert any("link was blocked" in p for p in result["problems"])


async def test_results_without_text_are_not_saved(session, monkeypatch):
    _, _, ctx = await setup(session, web_links={})
    FakeWeb(monkeypatch, results={None: [SearchResult("Empty", "https://p.com/1", "   ")]})
    result = await rc.research_client(ctx, "Nile Foods")
    assert len(result["sources"]) == 1
    assert result["new_findings_saved"] == 0


async def test_at_most_eight_findings_are_saved(session, monkeypatch):
    _, _, ctx = await setup(session, web_links={})
    many = [SearchResult(f"R{i}", f"https://p.com/{i}", "text") for i in range(12)]
    FakeWeb(monkeypatch, results={None: many})
    result = await rc.research_client(ctx, "Nile Foods")
    assert result["new_findings_saved"] == 8


async def test_blank_client_name(session, monkeypatch):
    _, _, ctx = await setup(session)
    FakeWeb(monkeypatch)
    assert await rc.research_client(ctx, "   ") == {"error": "Please tell me which client."}


async def test_unknown_client(session, monkeypatch):
    _, _, ctx = await setup(session)
    web = FakeWeb(monkeypatch)
    assert await rc.research_client(ctx, "Nobody Ltd") == {"error": NOT_FOUND}
    assert web.fetched == [] and web.searches == []


async def test_client_without_access_looks_like_an_unknown_client(session, monkeypatch):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    await make_customer(session, tenant, "Cairo Fitness", assigned_to=[omar])
    web = FakeWeb(monkeypatch)
    result = await rc.research_client(make_ctx(session, sara), "Cairo Fitness")
    assert result == {"error": NOT_FOUND}
    assert web.searches == []
    assert (await saved(session)) == []


async def test_several_matches_ask_the_user(session, monkeypatch):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", "C001", assigned_to=[sara])
    await make_customer(session, tenant, "Nile Bank", "C002", assigned_to=[sara])
    web = FakeWeb(monkeypatch)
    result = await rc.research_client(make_ctx(session, sara), "Nile")
    assert "Several clients match" in result["error"]
    assert {m["client_id"] for m in result["matches"]} == {"C001", "C002"}
    assert web.searches == []


async def test_exact_name_picks_one_of_several_matches(session, monkeypatch):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile", "C001", assigned_to=[sara])
    await make_customer(session, tenant, "Nile Bank", "C002", assigned_to=[sara])
    FakeWeb(monkeypatch)
    result = await rc.research_client(make_ctx(session, sara), "nile")
    assert result["client"]["client_id"] == "C001"


async def test_hourly_web_limit_stops_the_research(session, monkeypatch):
    sara, _, ctx = await setup(session)
    web = FakeWeb(monkeypatch)
    while web_limiter.allow(str(sara.id)):
        pass
    result = await rc.research_client(ctx, "Nile Foods")
    assert result == {"error": rc.WEB_LIMIT}
    assert web.fetched == [] and web.searches == []


async def test_limit_reached_part_way_stops_before_any_web_call(session, monkeypatch):
    sara, _, ctx = await setup(session)  # needs 5 web calls
    web = FakeWeb(monkeypatch)
    for _ in range(28):  # only 2 of the 30 hourly calls remain
        web_limiter.allow(str(sara.id))
    assert await rc.research_client(ctx, "Nile Foods") == {"error": rc.WEB_LIMIT}
    assert web.fetched == [] and web.searches == []


def test_helper_functions():
    assert rc._domain("https://www.Nile.example/path") == "nile.example"
    assert rc._domain("not a url") == ""
    assert rc._handle("https://facebook.com/nilefoods/posts") == "nilefoods"
    assert rc._handle("https://facebook.com") == ""


# ---- the whole agent loop ---------------------------------------------------------------------


async def test_agent_researches_a_client_and_answers(session, monkeypatch):
    """Message -> model calls research_client -> findings saved -> final answer is stored."""
    sara, customer, _ = await setup(session)
    FakeWeb(monkeypatch)
    model = scripted_model(
        tool_call("research_client", client="Nile Foods"),
        text_reply("Nile Foods opened a factory. Source: https://nile.example/"),
    )
    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: model)
    monkeypatch.setattr(runner, "extract_preferences", _no_preferences)

    answer = await runner.handle_message(session, sara, "Any news about Nile Foods?")

    assert answer == "Nile Foods opened a factory. Source: https://nile.example/"
    rows = await saved(session)
    assert len(rows) == 1 and rows[0].customer_id == customer.id
    actions = [
        r.action
        for r in (await session.execute(select(AuditLog).order_by(AuditLog.created_at))).scalars()
    ]
    assert "tool.research_client" in actions
    core.build_agent.cache_clear()


async def _no_preferences(text, allowed, current):
    return [], 0, 0
