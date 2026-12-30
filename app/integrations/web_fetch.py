import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin

import httpx
import trafilatura

from app.integrations import crawler
from app.limits import get_limits
from app.security.url_safety import check_url

ALLOWED_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
HEADERS = {
    "User-Agent": "IntegrityAgent/0.1 (company research assistant)",
    "Accept": "text/html,text/plain;q=0.9",
}
_LINK_RE = re.compile(
    r"<a\s[^>]*?href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL
)
_TAG_RE = re.compile(r"<[^>]+>")
MAX_LINKS = 200
logger = logging.getLogger(__name__)


class FetchError(Exception):
    """The page could not be read. The message is safe to show to the user."""


class PageTooLarge(FetchError):
    """A browser would not help here, so there is no second attempt."""


@dataclass
class FetchedPage:
    url: str
    title: str
    text: str
    truncated: bool
    links: list[tuple[str, str]] = field(default_factory=list)
    engine: str = "http"


def _links(raw: str, base_url: str) -> list[tuple[str, str]]:
    """Links of an HTML page as (absolute url, text). Only http(s), without duplicates."""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for href, inner in _LINK_RE.findall(raw):
        url = urljoin(base_url, href.strip())
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        found.append((url, " ".join(_TAG_RE.sub(" ", inner).split())[:100]))
        if len(found) >= MAX_LINKS:
            break
    return found


def _extract(raw: str, content_type: str, max_chars: int) -> tuple[str, str, bool]:
    if content_type == "text/plain":
        text, title = raw, ""
    else:
        text = trafilatura.extract(raw, include_comments=False, include_tables=True) or ""
        meta = trafilatura.extract_metadata(raw)
        title = (meta.title or "") if meta else ""
    text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    truncated = len(text) > max_chars
    return text[:max_chars], title[:200], truncated


async def _download(url: str) -> tuple[str, str, str]:
    """Return (final_url, content_type, decoded body). Checks every redirect step."""
    limits = get_limits()
    current = await check_url(url)
    async with httpx.AsyncClient(
        timeout=limits.fetch_timeout_seconds, follow_redirects=False, headers=HEADERS
    ) as client:
        for _ in range(limits.max_redirects + 1):
            async with client.stream("GET", current) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise FetchError("the website sent a broken redirect")
                    current = await check_url(urljoin(current, location))
                    continue
                if response.status_code >= 400:
                    raise FetchError(f"the website answered with status {response.status_code}")
                content_type = (
                    response.headers.get("content-type", "").split(";")[0].strip().lower()
                )
                if content_type not in ALLOWED_TYPES:
                    raise FetchError(f"unsupported content type: {content_type or 'unknown'}")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > limits.fetch_max_bytes:
                        raise PageTooLarge("the page is too large")
                try:
                    decoded = bytes(body).decode(response.encoding or "utf-8", errors="replace")
                except LookupError:
                    decoded = bytes(body).decode("utf-8", errors="replace")
                return current, content_type, decoded
    raise FetchError("too many redirects")


async def _fetch_plain(url: str) -> FetchedPage:
    limits = get_limits()
    try:
        async with asyncio.timeout(limits.fetch_timeout_seconds * 2):
            final_url, content_type, raw = await _download(url)
    except TimeoutError:
        raise FetchError("the website took too long to answer") from None
    except httpx.HTTPError as exc:
        raise FetchError(f"could not reach the website: {type(exc).__name__}") from exc

    text, title, truncated = await asyncio.to_thread(
        _extract, raw, content_type, limits.web_page_max_chars
    )
    if not text:
        raise FetchError("I could not find readable text on that page")
    links = _links(raw, final_url) if content_type != "text/plain" else []
    return FetchedPage(url=final_url, title=title, text=text, truncated=truncated, links=links)


async def fetch_page(url: str) -> FetchedPage:
    """Read a page. Plain download first (fast); the Crawl4AI browser when that fails or is empty.

    UnsafeUrl is never retried. If the browser also fails, the plain result or error is returned.
    """
    limits = get_limits()
    began = time.monotonic()
    plain: FetchedPage | None = None
    plain_error: FetchError | None = None
    try:
        plain = await _fetch_plain(url)
    except PageTooLarge:
        raise
    except FetchError as exc:
        plain_error = exc

    if plain is not None and len(plain.text) >= limits.crawl_min_text_chars:
        logger.info("read %s with http in %.1fs", plain.url, time.monotonic() - began)
        return plain
    if not crawler.crawl_enabled():
        if plain is not None:
            return plain
        assert plain_error is not None
        raise plain_error

    try:
        crawled = await crawler.crawl_page(url)
    except crawler.CrawlError as exc:
        logger.info("read %s: browser failed (%s), using the plain result", url[:200], exc)
        if plain is not None:
            return plain
        raise FetchError(str(exc)) from exc

    if plain is not None and len(crawled.markdown) <= len(plain.text):
        return plain
    logger.info("read %s with the browser in %.1fs", crawled.url, time.monotonic() - began)
    return FetchedPage(
        url=crawled.url,
        title=crawled.title or (plain.title if plain else ""),
        text=crawled.markdown,
        truncated=len(crawled.markdown) >= limits.web_page_max_chars,
        links=plain.links if plain else [],
        engine="browser",
    )
