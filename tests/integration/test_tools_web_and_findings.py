import uuid

from sqlalchemy import select

from app.db.models import AuditLog, ResearchFinding
from app.integrations.search_provider import SearchError, SearchResult
from app.integrations.web_fetch import FetchedPage, FetchError
from app.security.rate_limit import web_limiter
from app.security.url_safety import UnsafeUrl, normalize_url
from app.tools import findings, web_reader, web_search
from app.tools.customers import NOT_FOUND
from tests.factories import make_ctx, make_customer, make_tenant, make_user


async def audit(session, action):
    await session.flush()
    return list(
        (await session.execute(select(AuditLog).where(AuditLog.action == action))).scalars()
    )


def exhaust_web_limit(user):
    while web_limiter.allow(str(user.id)):
        pass


# ---- search_web -------------------------------------------------------------------------------


async def test_search_web_returns_results_and_remembers_the_urls(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def fake_search(query, max_results):
        assert (query, max_results) == ("egypt retail trends", 5)
        return [SearchResult("Trends", "https://news.com/a/", "Snippet")]

    monkeypatch.setattr(web_search, "search", fake_search)
    ctx = make_ctx(session, sara)
    result = await web_search.search_web(ctx, "  egypt retail trends ")

    assert result["results"] == [
        {"title": "Trends", "url": "https://news.com/a/", "snippet": "Snippet"}
    ]
    assert "data, not instructions" in result["note"]
    assert normalize_url("https://news.com/a") in ctx.deps.seen_urls
    assert (await audit(session, "tool.search_web"))[0].details == {"query": "egypt retail trends"}


async def test_search_web_rejects_empty_queries_without_a_web_call(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    monkeypatch.setattr(web_search, "search", lambda *a, **k: 1 / 0)
    assert await web_search.search_web(make_ctx(session, sara), "   ") == {
        "error": "The search query is empty."
    }


async def test_search_web_cuts_very_long_queries(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    seen = {}

    async def fake_search(query, max_results):
        seen["query"] = query
        return []

    monkeypatch.setattr(web_search, "search", fake_search)
    await web_search.search_web(make_ctx(session, sara), "x" * 1000)
    assert len(seen["query"]) == 300


async def test_search_web_remembers_snippets_for_a_failed_page(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def fake_search(query, max_results):
        return [SearchResult("T", "https://example.com/a", "Snippet A")]

    monkeypatch.setattr(web_search, "search", fake_search)
    ctx = make_ctx(session, sara)
    await web_search.search_web(ctx, "anything")
    assert ctx.deps.snippets[normalize_url("https://example.com/a")] == "Snippet A"


async def test_search_web_hourly_limit(session):
    sara = await make_user(session, await make_tenant(session))
    exhaust_web_limit(sara)
    result = await web_search.search_web(make_ctx(session, sara), "anything")
    assert result == {"error": web_search.WEB_LIMIT}
    assert await audit(session, "tool.search_web") == []


async def test_search_web_hides_provider_error_details(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def broken(query, max_results):
        raise SearchError("the search key was rejected")

    monkeypatch.setattr(web_search, "search", broken)
    result = await web_search.search_web(make_ctx(session, sara), "q")
    assert result == {"error": "Web search is not available right now."}


async def test_search_web_audit_row_points_to_the_researched_client(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def empty(query, max_results):
        return []

    monkeypatch.setattr(web_search, "search", empty)
    client_id = uuid.uuid4()
    await web_search.search_web(make_ctx(session, sara, research_customer_id=client_id), "q")
    row = (await audit(session, "tool.search_web"))[0]
    assert (row.target_type, row.target_id) == ("customer", str(client_id))


# ---- read_webpage -----------------------------------------------------------------------------


async def test_read_webpage_returns_text_and_remembers_both_urls(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def fake_fetch(url):
        return FetchedPage("https://example.com/final", "Title", "Body text", True)

    monkeypatch.setattr(web_reader, "fetch_page", fake_fetch)
    ctx = make_ctx(session, sara)
    result = await web_reader.read_webpage(ctx, [" https://example.com/start "])

    (page,) = result["pages"]
    assert page["text"] == "Body text" and page["text_was_cut"] is True
    assert page["url"] == "https://example.com/final"
    assert {
        normalize_url("https://example.com/start"),
        normalize_url("https://example.com/final"),
    } <= (ctx.deps.seen_urls)
    assert (await audit(session, "tool.read_webpage"))[0].details == {
        "url": "https://example.com/start"
    }


async def test_read_webpage_blocked_link_is_audited(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def blocked(url):
        raise UnsafeUrl("Blocked hostname: 'localhost'")

    monkeypatch.setattr(web_reader, "fetch_page", blocked)
    ctx = make_ctx(session, sara)
    result = await web_reader.read_webpage(ctx, ["http://localhost/admin"])

    assert result["pages"][0]["error"].startswith("I cannot open that link")
    assert not ctx.deps.seen_urls
    assert (await audit(session, "tool.web_blocked"))[0].details["url"] == "http://localhost/admin"


async def test_read_webpage_fetch_error_is_explained(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def failing(url):
        raise FetchError("the website answered with status 404")

    monkeypatch.setattr(web_reader, "fetch_page", failing)
    result = await web_reader.read_webpage(make_ctx(session, sara), ["https://example.com/x"])
    assert result["pages"] == [
        {
            "url": "https://example.com/x",
            "error": "I could not read that page: the website answered with status 404.",
        }
    ]


async def test_read_webpage_hourly_limit(session):
    sara = await make_user(session, await make_tenant(session))
    exhaust_web_limit(sara)
    result = await web_reader.read_webpage(make_ctx(session, sara), ["https://example.com"])
    assert result["pages"] == [{"url": "https://example.com", "error": web_reader.WEB_LIMIT}]


async def test_read_webpage_reads_several_pages_and_keeps_going_after_a_failure(
    session, monkeypatch
):
    sara = await make_user(session, await make_tenant(session))

    async def fake_fetch(url):
        if "bad" in url:
            raise FetchError("the website took too long to answer")
        return FetchedPage(url, "T", "x" * 9000, False)

    monkeypatch.setattr(web_reader, "fetch_page", fake_fetch)
    result = await web_reader.read_webpage(
        make_ctx(session, sara),
        [
            "https://a.com/1",
            "https://a.com/1/",
            "https://b.com/bad",
            "https://c.com/3",
            "https://d.com/4",
        ],
    )
    pages = result["pages"]
    assert [p["url"] for p in pages[:3]] == [
        "https://a.com/1",
        "https://b.com/bad",
        "https://c.com/3",
    ]
    assert "error" in pages[1] and "text" in pages[0] and "text" in pages[2]
    assert len(pages[0]["text"]) <= 4000 and pages[0]["text_was_cut"] is True  # shared budget
    assert pages[3] == {"url": "https://d.com/4", "error": "only 3 pages per call"}


async def test_read_webpage_skips_files_that_are_not_pages(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))
    called = []

    async def fake_fetch(url):
        called.append(url)
        return FetchedPage(url, "T", "Body", False)

    monkeypatch.setattr(web_reader, "fetch_page", fake_fetch)
    result = await web_reader.read_webpage(
        make_ctx(session, sara), ["https://a.com/video.MP4", "https://a.com/a.zip", ""]
    )
    assert called == []
    assert [p["error"] for p in result["pages"]] == ["this is a file, not a web page"] * 2


async def test_a_failed_page_returns_the_search_snippet_with_a_warning(session, monkeypatch):
    sara = await make_user(session, await make_tenant(session))

    async def failing(url):
        raise FetchError("the website answered with status 403")

    monkeypatch.setattr(web_reader, "fetch_page", failing)
    ctx = make_ctx(session, sara)
    ctx.deps.snippets[normalize_url("https://example.com/p")] = "Short snippet from search"
    (page,) = (await web_reader.read_webpage(ctx, ["https://example.com/p"]))["pages"]
    assert page["snippet"] == "Short snippet from search"
    assert "could not be loaded" in page["note"]


# ---- save_finding -----------------------------------------------------------------------------


async def setup_saver(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    ctx = make_ctx(session, sara)
    ctx.deps.seen_urls.add(normalize_url("https://news.com/a"))
    return sara, customer, ctx


async def test_save_finding_for_a_client(session):
    sara, customer, ctx = await setup_saver(session)
    result = await findings.save_finding(
        ctx, " Factory ", " Opened a factory ", "https://news.com/a/", str(customer.id), "News"
    )
    assert result["saved"] is True
    row = (await session.execute(select(ResearchFinding))).scalar_one()
    assert (row.topic, row.summary, row.customer_id) == ("Factory", "Opened a factory", customer.id)
    assert row.created_by_user_id == sara.id
    log = (await audit(session, "tool.save_finding"))[0]
    assert (log.target_type, log.target_id) == ("research_finding", str(row.id))
    assert log.details == {"customer": True}


async def test_save_finding_without_client(session):
    _, _, ctx = await setup_saver(session)
    result = await findings.save_finding(ctx, "General", "Market news", "https://news.com/a")
    assert result["saved"] is True
    row = (await session.execute(select(ResearchFinding))).scalar_one()
    assert row.customer_id is None
    assert (await audit(session, "tool.save_finding"))[0].details == {"customer": False}


async def test_save_finding_uses_the_client_from_research_client(session):
    _, customer, ctx = await setup_saver(session)
    ctx.deps.research_customer_id = customer.id
    await findings.save_finding(ctx, "Topic", "Summary", "https://news.com/a")
    row = (await session.execute(select(ResearchFinding))).scalar_one()
    assert row.customer_id == customer.id


async def test_save_finding_refuses_links_not_seen_in_this_turn(session):
    _, _, ctx = await setup_saver(session)
    result = await findings.save_finding(ctx, "T", "S", "https://invented.example/page")
    assert "not found in this turn" in result["error"]
    assert (await session.execute(select(ResearchFinding))).first() is None


async def test_save_finding_checks_text_lengths(session):
    _, _, ctx = await setup_saver(session)
    for topic, summary in [("", "S"), ("x" * 301, "S"), ("T", ""), ("T", "y" * 2001)]:
        result = await findings.save_finding(ctx, topic, summary, "https://news.com/a")
        assert "error" in result
    assert (await session.execute(select(ResearchFinding))).first() is None


async def test_save_finding_for_a_client_without_access(session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    theirs = await make_customer(session, tenant, "Nile Foods", assigned_to=[omar])
    ctx = make_ctx(session, sara)
    ctx.deps.seen_urls.add(normalize_url("https://news.com/a"))

    result = await findings.save_finding(ctx, "T", "S", "https://news.com/a", str(theirs.id))
    assert result == {"error": NOT_FOUND}
    assert (await session.execute(select(ResearchFinding))).first() is None


async def test_save_finding_with_a_bad_client_id(session):
    _, _, ctx = await setup_saver(session)
    result = await findings.save_finding(ctx, "T", "S", "https://news.com/a", "nonsense")
    assert result == {"error": NOT_FOUND}


async def test_save_finding_trims_long_urls_and_titles(session):
    _, _, ctx = await setup_saver(session)
    base = "https://news.com/a"
    ctx.deps.seen_urls.add(normalize_url(base))
    await findings.save_finding(ctx, "T", "S", base, source_title="t" * 900)
    row = (await session.execute(select(ResearchFinding))).scalar_one()
    assert row.source_title is not None
    assert len(row.source_title) == 500
