from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Any

from app.config import get_settings
from app.limits import get_limits
from app.security.url_safety import check_url

os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")

logger = logging.getLogger(__name__)

USER_AGENT = "IntegrityAgent/0.1 (company research assistant)"


class CrawlError(Exception):
    """The browser could not read the page. The message is safe to show to the user."""


@dataclass
class CrawledPage:
    url: str
    title: str
    markdown: str


_crawler: Any = None
_start_lock: asyncio.Lock | None = None
_slots: tuple[asyncio.AbstractEventLoop, asyncio.Semaphore] | None = None


def crawl_enabled() -> bool:
    return get_settings().crawl_enabled


def _slot() -> asyncio.Semaphore:
    """A limit on parallel pages. Rebuilt if the event loop changed (tests, restarts)."""
    global _slots
    loop = asyncio.get_running_loop()
    if _slots is None or _slots[0] is not loop:
        _slots = (loop, asyncio.Semaphore(get_limits().crawl_concurrency))
    return _slots[1]


def _browser_options() -> dict[str, Any]:
    """Which browser to use: one you started (CDP), an installed Chrome, or Crawl4AI's Chromium."""
    settings = get_settings()
    options: dict[str, Any] = {"verbose": False, "user_agent": USER_AGENT}
    cdp_url = settings.crawl_browser_cdp_url.strip()
    channel = settings.crawl_browser_channel.strip()
    if cdp_url:
        options.update(browser_mode="custom", cdp_url=cdp_url)
    else:
        options["headless"] = True
        if channel:
            options.update(chrome_channel=channel, channel=channel)
    return options


async def _get_crawler() -> Any:
    global _crawler, _start_lock
    if _crawler is not None:
        return _crawler
    if _start_lock is None:
        _start_lock = asyncio.Lock()
    async with _start_lock:
        if _crawler is None:
            try:
                from crawl4ai import AsyncWebCrawler, BrowserConfig

                crawler = AsyncWebCrawler(config=BrowserConfig(**_browser_options()))
                await crawler.start()
            except Exception as exc:
                logger.warning(
                    "crawler could not start: %s: %s", type(exc).__name__, str(exc)[:200]
                )
                raise CrawlError("the page reader is not available right now") from exc
            _crawler = crawler
    return _crawler


async def close_crawler() -> None:
    """Close the shared browser so no Chromium process stays behind."""
    global _crawler
    crawler, _crawler = _crawler, None
    if crawler is not None:
        try:
            await crawler.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("crawler close failed: %s", type(exc).__name__)


def cut_text(text: str, max_chars: int) -> tuple[str, bool]:
    """Shorten at a paragraph or sentence end, not in the middle of a word."""
    if len(text) <= max_chars:
        return text, False
    head = text[:max_chars]
    for mark in ("\n\n", "\n", ". "):
        pos = head.rfind(mark)
        if pos > max_chars * 0.6:
            return head[: pos + len(mark)].rstrip(), True
    return head.rstrip(), True


def _run_config(timeout_seconds: int) -> Any:
    from crawl4ai import CacheMode, CrawlerRunConfig
    from crawl4ai.content_filter_strategy import PruningContentFilterLXML
    from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

    return CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        verbose=False,
        page_timeout=timeout_seconds * 1000,
        word_count_threshold=10,
        remove_overlay_elements=True,
        excluded_tags=["nav", "footer", "aside", "form", "script", "style"],
        markdown_generator=DefaultMarkdownGenerator(
            content_filter=PruningContentFilterLXML(threshold=0.45, threshold_type="dynamic")
        ),
    )


def _markdown_of(result: Any) -> str:
    markdown = result.markdown
    if markdown is None:
        return ""
    fit = getattr(markdown, "fit_markdown", "") or ""
    return str(fit or getattr(markdown, "raw_markdown", "") or markdown).strip()


async def crawl_page(url: str, max_chars: int | None = None) -> CrawledPage:
    """Open one public page in the browser and return clean Markdown. Raises CrawlError."""
    limits = get_limits()
    max_chars = max_chars or limits.web_page_max_chars
    start_url = await check_url(url)  # raises UnsafeUrl for local or internal addresses
    crawler = await _get_crawler()
    began = time.monotonic()
    try:
        async with _slot():
            result = await asyncio.wait_for(
                crawler.arun(start_url, config=_run_config(limits.crawl_timeout_seconds)),
                timeout=limits.crawl_timeout_seconds + 5,
            )
    except TimeoutError:
        raise CrawlError("the website took too long to load") from None
    except Exception as exc:
        logger.warning("crawl failed: %s: %s", type(exc).__name__, str(exc)[:200])
        raise CrawlError("the website could not be opened in the browser") from exc

    if not result.success:
        status = getattr(result, "status_code", None)
        raise CrawlError(
            f"the website answered with status {status}"
            if status
            else "the website could not be loaded"
        )
    final_url = await check_url(result.redirected_url or start_url)  # redirects must stay public
    text = _markdown_of(result)
    if not text:
        raise CrawlError("I could not find readable text on that page")
    text, _ = cut_text(text, max_chars)
    title = str((getattr(result, "metadata", None) or {}).get("title") or "")[:200]
    logger.info("crawled %s in %.1fs (%d chars)", final_url, time.monotonic() - began, len(text))
    return CrawledPage(url=final_url, title=title, markdown=text)
