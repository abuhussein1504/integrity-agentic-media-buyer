import asyncio
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.models import Customer
from app.db.repositories import customers as customers_repo
from app.db.repositories import profiles as profiles_repo
from app.db.repositories import research as research_repo
from app.db.repositories.audit import log_action
from app.integrations.search_provider import SearchError, search
from app.integrations.web_fetch import FetchError, fetch_page
from app.security.guards import UNTRUSTED_NOTE
from app.security.rate_limit import web_limiter
from app.security.url_safety import UnsafeUrl, normalize_url

logger = logging.getLogger(__name__)

NOT_FOUND = "Client not found, or you do not have access to it."
WEB_LIMIT = "The hourly web limit was reached. Please try again later."
SOCIAL_DOMAINS = {
    "facebook": "facebook.com",
    "instagram": "instagram.com",
}
MAX_SOCIAL_LINKS = 2
MAX_SAVED = 8
# Results that are not real updates: download files and pages that failed to load.
BAD_EXTENSIONS = (
    ".whl",
    ".zip",
    ".gz",
    ".tgz",
    ".tar",
    ".bz2",
    ".xz",
    ".7z",
    ".rar",
    ".exe",
    ".msi",
    ".dmg",
    ".pkg",
    ".deb",
    ".rpm",
    ".apk",
    ".iso",
    ".jar",
)
FAILED_PAGE_MARKERS = (
    "fallback page",
    "script issues",
    "enable javascript",
    "javascript is disabled",
    "javascript is required",
    "access denied",
    "403 forbidden",
    "404 not found",
    "page not found",
    "just a moment",
    "captcha",
    "verify you are human",
    "cookies are disabled",
)
MAX_EXTRA_PAGES = 3  # news, blog or press pages found through the home page
NEWS_WORDS = (
    "news",
    "blog",
    "press",
    "update",
    "article",
    "media",
    "stories",
    "story",
    "announce",
    "أخبار",
    "اخبار",
    "مدونة",
    "مقال",
    "الصحافة",
)

Source = dict[str, Any]  # keys starting with "_" are internal and never sent to the model


def _domain(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


def _handle(url: str) -> str:
    parts = [p for p in urlsplit(url).path.split("/") if p]
    return parts[0] if parts else ""


def _pick(found: list[Customer], query: str) -> Customer | None:
    if len(found) == 1:
        return found[0]
    q = query.strip().lower()
    exact = [c for c in found if c.name.lower() == q or c.external_id.lower() == q]
    return exact[0] if len(exact) == 1 else None


def is_real_update(source: Source) -> bool:
    """False for download links (.whl, .zip, ...) and for pages that did not really load."""
    if urlsplit(source["url"]).path.lower().endswith(BAD_EXTENSIONS):
        return False
    start = f"{source.get('title') or ''} {(source.get('_excerpt') or '')[:300]}".lower()
    return not any(marker in start for marker in FAILED_PAGE_MARKERS)


def _about(sources: list[Source]) -> str | None:
    """A short description of the client taken from the start of its own home page."""
    for source in sources:
        if source["kind"] != "client_website_page":
            continue
        title = (source.get("title") or "").strip()
        raw = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", source.get("_excerpt") or "")
        body = " ".join(raw.split())[:300]
        if len(body) == 300:
            body = body.rsplit(" ", 1)[0] + "..."
        if title and not body.lower().startswith(title.lower()):
            body = f"{title}. {body}".strip()
        return body or None
    return None


def _source_from_page(page: Any, text_chars: int) -> Source:
    return {
        "kind": "client_website_page",
        "url": page.url,
        "title": page.title,
        "text": page.text[:text_chars],
        "_excerpt": page.text[:1500],  # what is saved: enough to tell later if the page changed
    }


def _news_links(page: Any, website_domain: str) -> list[str]:
    """Pages of the same website that look like news, blog or press pages."""
    found: list[str] = []
    for url, label in page.links:
        if _domain(url) != website_domain or normalize_url(url) == normalize_url(page.url):
            continue
        haystack = f"{urlsplit(url).path} {label}".lower()
        if any(word in haystack for word in NEWS_WORDS) and url not in found:
            found.append(url)
        if len(found) >= MAX_EXTRA_PAGES:
            break
    return found


async def _extra_page(url: str) -> list[Source]:
    try:
        page = await fetch_page(url)
    except (UnsafeUrl, FetchError) as exc:
        logger.info("skipped a news page: %s", exc)
        return []
    return [_source_from_page(page, 1200)]


async def _website_pages(url: str, user_key: str) -> tuple[list[Source], str | None]:
    """The home page, then up to MAX_EXTRA_PAGES news pages found on it."""
    try:
        page = await fetch_page(url)
    except UnsafeUrl as exc:
        return [], f"the client's website link was blocked: {exc}"
    except FetchError as exc:
        return [], f"could not read the client's website: {exc}"
    sources = [_source_from_page(page, 2000)]
    extra = _news_links(page, _domain(page.url))
    allowed = [link for link in extra if web_limiter.allow(user_key)]
    for result in await asyncio.gather(*(_extra_page(link) for link in allowed)):
        sources.extend(result)
    return sources, None


async def _search_source(
    kind: str, query: str, domains: list[str] | None, time_range: str | None
) -> tuple[list[Source], str | None]:
    try:
        results = await search(query, 3, include_domains=domains, time_range=time_range)
    except SearchError as exc:
        logger.warning("%s failed: %s", kind, exc)
        return [], f"{kind} did not work: {exc}"
    sources: list[Source] = [
        {
            "kind": kind,
            "url": r.url,
            "title": r.title,
            "snippet": r.snippet[:300],
            "_excerpt": r.snippet[:300],
        }
        for r in results
    ]
    return sources, None


async def research_client(
    ctx: RunContext[AgentDeps], client: str, focus: str | None = None
) -> dict[str, Any]:
    """Research the latest public updates about one of OUR clients.

    Use this whenever the user asks for news, updates or online activity of a client.
    It reads the website and social pages saved in the client's data, searches them for
    recent updates, saves what it finds, and returns the sources.

    Args:
        client: The client name or client id, as the user wrote it.
        focus: Optional topic, for example "new campaigns" or "product launches".
    """
    deps = ctx.deps
    query = client.strip()
    if not query:
        return {"error": "Please tell me which client."}

    found = await customers_repo.find_customers(deps.session, deps.user, query, limit=5)
    if not found:
        return {"error": NOT_FOUND}
    customer = _pick(found, query)
    if customer is None:
        return {
            "error": "Several clients match. Ask the user which one they mean.",
            "matches": [{"client_id": c.external_id, "name": c.name} for c in found],
        }

    return await research_customer(deps, customer, focus)


async def research_customer(
    deps: AgentDeps, customer: Customer, focus: str | None = None
) -> dict[str, Any]:
    """Research one client the caller already checked access for. Used by the tool and by jobs."""
    deps.research_customer_id = customer.id  # from now on, web audit rows point to this client
    links = {k: v for k, v in (customer.web_links or {}).items() if v}
    focus_text = (focus or "latest news and updates").strip()[:100]

    # Plan the web calls.
    tasks = []
    website = links.get("website")
    if website:
        tasks.append(_website_pages(website, str(deps.user.id)))
        domain = _domain(website)
        if domain:
            tasks.append(
                _search_source(
                    "client_site_search", f"{customer.name} {focus_text}", [domain], None
                )
            )
    social_used = 0
    for key, social_domain in SOCIAL_DOMAINS.items():
        url = links.get(key)
        if url and social_used < MAX_SOCIAL_LINKS:
            social_used += 1
            handle = _handle(url)
            tasks.append(
                _search_source(
                    f"{key}_search",
                    f"{customer.name} {handle} {focus_text}".strip(),
                    [social_domain],
                    "month",
                )
            )
    tasks.append(_search_source("general_web", f"{customer.name} {focus_text}", None, "month"))

    await log_action(
        deps.session,
        deps.user,
        "tool.research_client",
        target_type="customer",
        target_id=str(customer.id),
        details={"links_on_file": list(links), "focus": focus_text, "web_calls": len(tasks)},
    )
    for _ in tasks:
        if not web_limiter.allow(str(deps.user.id)):
            for task in tasks:
                task.close()  # avoid "coroutine was never awaited" warnings
            return {"error": WEB_LIMIT}

    outcomes = await asyncio.gather(*tasks)

    problems: list[str] = []
    if not links:
        problems.append("No website or social page is saved for this client.")
    sources: list[Source] = []
    seen: set[str] = set()
    skipped = 0
    for found_sources, problem in outcomes:
        if problem:
            problems.append(problem)
        for source in found_sources:
            key = normalize_url(source["url"])
            if key in seen:
                continue
            if not is_real_update(source):
                skipped += 1
                continue
            seen.add(key)
            deps.seen_urls.add(key)
            sources.append(source)

    if links:  # remember what we learned about the client, even when nothing is new
        await profiles_repo.upsert_profile(
            deps.session,
            deps.user,
            customer.id,
            _about(sources),
            [{"url": s["url"][:2000], "title": (s.get("title") or "")[:200]} for s in sources[:5]],
        )

    # Save what was found, with the client and the user.
    saved = 0
    for source in sources:
        if saved >= MAX_SAVED:
            break
        excerpt = (source.get("_excerpt") or "").strip()
        if not excerpt:
            continue
        if await research_repo.finding_unchanged(
            deps.session, deps.user, customer.id, source["url"][:2000], excerpt
        ):
            continue  # the page says the same as when we saved it: nothing new
        title = (source.get("title") or "").strip()
        await research_repo.add_finding(
            deps.session,
            deps.user,
            topic=f"{customer.name}: {title or source['kind']}"[:300],
            summary=excerpt,
            source_url=source["url"][:2000],
            source_title=title[:500] or None,
            customer_id=customer.id,
        )
        saved += 1

    return {
        "note": UNTRUSTED_NOTE,
        "client": {"name": customer.name, "client_id": customer.external_id},
        "links_on_file": list(links) or "none",
        "new_findings_saved": saved,
        "skipped_low_quality": skipped,
        "sources": [{k: v for k, v in s.items() if not k.startswith("_")} for s in sources],
        "problems": problems,
        "reminder": (
            "Results of kind general_web may describe another company with a similar name. "
            "Say clearly which results come from the client's own website or pages."
        ),
    }
