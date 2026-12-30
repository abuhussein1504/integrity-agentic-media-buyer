import logging
from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories.audit import log_action
from app.integrations.search_provider import SearchError, search
from app.limits import get_limits
from app.security.guards import UNTRUSTED_NOTE
from app.security.rate_limit import web_limiter
from app.security.url_safety import normalize_url

logger = logging.getLogger(__name__)

WEB_LIMIT = "The hourly web limit was reached. Please try again later."


async def search_web(ctx: RunContext[AgentDeps], query: str) -> dict[str, Any]:
    """Search the web for current public information that is NOT about one of our clients.

    For news or updates about one of our clients, use research_client instead.
    Returns titles, links and short snippets. Use short queries of 3 to 10 words.
    Never put private client details (emails, phones, notes) in the query.

    Args:
        query: What to search for.
    """
    deps = ctx.deps
    query = query.strip()[:300]
    if not query:
        return {"error": "The search query is empty."}
    if not web_limiter.allow(str(deps.user.id)):
        return {"error": WEB_LIMIT}

    await log_action(
        deps.session, deps.user, "tool.search_web", details={"query": query}, **deps.audit_target()
    )
    try:
        results = await search(query, get_limits().search_max_results)
    except SearchError as exc:
        logger.warning("search failed: %s", exc)
        return {"error": "Web search is not available right now."}

    for result in results:
        deps.seen_urls.add(normalize_url(result.url))
        deps.snippets[normalize_url(result.url)] = result.snippet
    return {
        "note": UNTRUSTED_NOTE,
        "results": [
            {"title": r.title, "url": r.url, "snippet": r.snippet} for r in results
        ],
    }
