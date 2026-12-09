from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories.audit import log_action
from app.integrations.web_fetch import FetchError, fetch_page
from app.security.guards import UNTRUSTED_NOTE
from app.security.rate_limit import web_limiter
from app.security.url_safety import UnsafeUrl, normalize_url

WEB_LIMIT = "The hourly web limit was reached. Please try again later."


async def read_webpage(ctx: RunContext[AgentDeps], url: str) -> dict[str, Any]:
    """Open one public web page and return its readable text.

    Use a full http or https link, usually one returned by search_web or research_client.

    Args:
        url: The full link of the page to read.
    """
    deps = ctx.deps
    url = url.strip()
    if not web_limiter.allow(str(deps.user.id)):
        return {"error": WEB_LIMIT}

    await log_action(
        deps.session,
        deps.user,
        "tool.read_webpage",
        details={"url": url[:300]},
        **deps.audit_target(),
    )
    try:
        page = await fetch_page(url)
    except UnsafeUrl as exc:
        await log_action(
            deps.session,
            deps.user,
            "tool.web_blocked",
            details={"url": url[:300], "why": str(exc)},
            **deps.audit_target(),
        )
        return {"error": f"I cannot open that link: {exc}."}
    except FetchError as exc:
        return {"error": f"I could not read that page: {exc}."}

    deps.seen_urls.add(normalize_url(url))
    deps.seen_urls.add(normalize_url(page.url))
    return {
        "note": UNTRUSTED_NOTE,
        "url": page.url,
        "title": page.title,
        "text": page.text,
        "text_was_cut": page.truncated,
    }
