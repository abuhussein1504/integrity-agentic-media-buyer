import logging
import time
from typing import Any
from urllib.parse import urlsplit

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories.audit import log_action
from app.integrations.crawler import cut_text
from app.integrations.web_fetch import FetchError, fetch_page
from app.limits import get_limits
from app.security.guards import UNTRUSTED_NOTE
from app.security.rate_limit import web_limiter
from app.security.url_safety import UnsafeUrl, normalize_url

logger = logging.getLogger(__name__)

WEB_LIMIT = "The hourly web limit was reached. Please try again later."
SKIPPED_FILE_TYPES = (
    ".zip", ".rar", ".7z", ".gz", ".tar", ".tgz", ".exe", ".dmg", ".apk", ".iso", ".msi",
    ".mp4", ".mov", ".avi", ".mkv", ".mp3", ".wav",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
)  # fmt: skip


def _clean_urls(urls: list[str]) -> tuple[list[str], list[dict[str, str]]]:
    """Unique links. Files that are not web pages are skipped with a reason."""
    keep: list[str] = []
    skipped: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in urls:
        url = str(raw).strip()
        if not url:
            continue
        parts = urlsplit(url)
        key = normalize_url(url)
        # Odd schemes (file:, ftp:) are not skipped here: the safety check refuses them and logs it.
        if parts.path.lower().endswith(SKIPPED_FILE_TYPES):
            skipped.append({"url": url[:300], "error": "this is a file, not a web page"})
        elif key not in seen:
            seen.add(key)
            keep.append(url)
    return keep, skipped


async def _read_one(deps: AgentDeps, url: str, max_chars: int) -> dict[str, Any]:
    began = time.monotonic()
    if not web_limiter.allow(str(deps.user.id)):
        return {"url": url, "error": WEB_LIMIT}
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
        return {"url": url, "error": f"I cannot open that link: {exc}."}
    except FetchError as exc:
        logger.info("read_webpage failed %s: %s (%.1fs)", url[:200], exc, time.monotonic() - began)
        failed: dict[str, Any] = {"url": url, "error": f"I could not read that page: {exc}."}
        snippet = deps.snippets.get(normalize_url(url))
        if snippet:
            failed["snippet"] = snippet
            failed["note"] = (
                "The full page could not be loaded. Only this search snippet is known. "
                "Say so, and do not add details from the page."
            )
        return failed

    deps.seen_urls.add(normalize_url(url))
    deps.seen_urls.add(normalize_url(page.url))
    text, cut = cut_text(page.text, max_chars)
    return {
        "url": page.url,
        "title": page.title,
        "text": text,
        "text_was_cut": cut or page.truncated,
    }


async def read_webpage(ctx: RunContext[AgentDeps], urls: list[str]) -> dict[str, Any]:
    """Open 1 to 3 public web pages and return their readable text.

    Use full http or https links: ones the user pasted, or the 1 to 3 most relevant links from
    search_web when the snippets are not detailed enough. Pages that fail come back with an error
    and the others are still returned.

    Args:
        urls: The full links of the pages to read (at most 3).
    """
    deps = ctx.deps
    limits = get_limits()
    clean, skipped = _clean_urls(urls if isinstance(urls, list) else [str(urls)])
    if not clean and not skipped:
        return {"error": "There is no link to read."}
    extra = clean[limits.crawl_max_urls :]
    clean = clean[: limits.crawl_max_urls]
    max_chars = limits.web_page_max_chars if len(clean) <= 1 else limits.crawl_multi_page_max_chars

    pages: list[dict[str, Any]] = []
    for url in clean:
        pages.append(await _read_one(deps, url, max_chars))
    pages += skipped
    pages += [
        {"url": u[:300], "error": f"only {limits.crawl_max_urls} pages per call"} for u in extra
    ]
    return {"note": UNTRUSTED_NOTE, "pages": pages}
