"""The browser reader (Crawl4AI) and the plain-then-browser reading chain. No real browser is used."""

import asyncio
from types import SimpleNamespace

import pytest

from app.integrations import crawler, web_fetch
from app.integrations.crawler import CrawlError, crawl_page, cut_text
from app.integrations.web_fetch import FetchedPage, FetchError, PageTooLarge, fetch_page
from app.security.url_safety import UnsafeUrl

LONG = "Real page text. " * 40  # longer than crawl_min_text_chars


class FakeCrawler:
    """Stands in for crawl4ai.AsyncWebCrawler."""

    def __init__(self, result=None, error=None, delay=0.0):
        self.result, self.error, self.delay = result, error, delay
        self.calls, self.closed = [], 0
        self.running = self.peak = 0

    async def arun(self, url, config=None):
        self.calls.append(url)
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.error:
                raise self.error
            return self.result
        finally:
            self.running -= 1

    async def close(self):
        self.closed += 1


def ok_result(text="# Title\n\nBody of the page.", url="https://example.com/p", title="Hello"):
    return SimpleNamespace(
        success=True,
        status_code=200,
        redirected_url=url,
        metadata={"title": title},
        markdown=SimpleNamespace(fit_markdown=text, raw_markdown="raw " + text),
    )


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    async def allow(url: str) -> str:
        return url

    monkeypatch.setattr(crawler, "check_url", allow)
    monkeypatch.setattr(web_fetch, "check_url", allow)
    monkeypatch.setattr(crawler, "_crawler", None)
    monkeypatch.setattr(crawler, "_slots", None)
    monkeypatch.setattr(crawler, "_start_lock", None)


def use(monkeypatch, fake):
    monkeypatch.setattr(crawler, "_crawler", fake)
    return fake


def browser_on(monkeypatch, on=True):
    monkeypatch.setattr(crawler, "crawl_enabled", lambda: on)


# ---- crawl_page ----------------------------------------------------------------------------------


async def test_crawl_page_returns_clean_markdown_and_title(monkeypatch):
    use(monkeypatch, FakeCrawler(ok_result()))
    page = await crawl_page("https://example.com/p")
    assert (page.url, page.title) == ("https://example.com/p", "Hello")
    assert page.markdown == "# Title\n\nBody of the page."


async def test_crawl_page_falls_back_to_raw_markdown(monkeypatch):
    result = ok_result()
    result.markdown = SimpleNamespace(fit_markdown="", raw_markdown="raw text")
    use(monkeypatch, FakeCrawler(result))
    assert (await crawl_page("https://example.com/p")).markdown == "raw text"


@pytest.mark.parametrize(
    "fake, message",
    [
        (FakeCrawler(SimpleNamespace(success=False, status_code=403)), "status 403"),
        (FakeCrawler(SimpleNamespace(success=False, status_code=None)), "could not be loaded"),
        (FakeCrawler(error=RuntimeError("boom")), "could not be opened"),
        (FakeCrawler(ok_result(text="  ")), "could not find readable text"),
    ],
)
async def test_crawl_page_failures_become_one_safe_error(monkeypatch, fake, message):
    use(monkeypatch, fake)
    with pytest.raises(CrawlError, match=message):
        await crawl_page("https://example.com/p")


async def test_crawl_page_timeout(monkeypatch):
    use(monkeypatch, FakeCrawler(error=TimeoutError()))
    with pytest.raises(CrawlError, match="took too long"):
        await crawl_page("https://example.com/p")


async def test_a_redirect_to_an_internal_address_is_refused_after_the_crawl(monkeypatch):
    async def check(url: str) -> str:
        if "127.0.0.1" in url:
            raise UnsafeUrl("internal address")
        return url

    monkeypatch.setattr(crawler, "check_url", check)
    use(monkeypatch, FakeCrawler(ok_result(url="http://127.0.0.1/admin")))
    with pytest.raises(UnsafeUrl):
        await crawl_page("https://example.com/p")


async def test_an_unsafe_start_address_never_reaches_the_browser(monkeypatch):
    async def check(url: str) -> str:
        raise UnsafeUrl("internal address")

    monkeypatch.setattr(crawler, "check_url", check)
    fake = use(monkeypatch, FakeCrawler(ok_result()))
    with pytest.raises(UnsafeUrl):
        await crawl_page("http://localhost/")
    assert fake.calls == []


async def test_a_missing_browser_is_a_clean_error(monkeypatch):
    class Broken:
        def __init__(self, config=None):
            pass

        async def start(self):
            raise RuntimeError("Executable doesn't exist")

    import crawl4ai

    monkeypatch.setattr(crawl4ai, "AsyncWebCrawler", Broken)
    with pytest.raises(CrawlError, match="not available"):
        await crawl_page("https://example.com/p")


async def test_at_most_three_pages_are_open_at_once(monkeypatch):
    fake = use(monkeypatch, FakeCrawler(ok_result(), delay=0.02))
    await asyncio.gather(*(crawl_page(f"https://example.com/{i}") for i in range(8)))
    assert len(fake.calls) == 8 and fake.peak == 3


async def test_close_crawler_closes_the_browser_once(monkeypatch):
    fake = use(monkeypatch, FakeCrawler(ok_result()))
    await crawler.close_crawler()
    await crawler.close_crawler()
    assert fake.closed == 1 and crawler._crawler is None


def test_cut_text_cuts_at_a_paragraph_end():
    text = "First paragraph here.\n\nSecond paragraph is much longer and goes on and on."
    cut, was_cut = cut_text(text, 30)
    assert was_cut and cut == "First paragraph here."
    assert cut_text("short", 40) == ("short", False)
    word_cut, _ = cut_text("word " * 50, 22)
    assert not word_cut.endswith(" ") and len(word_cut) <= 22


# ---- fetch_page: plain first, then the browser --------------------------------------------------


def plain_returns(monkeypatch, page=None, error=None):
    async def fake(url):
        if error:
            raise error
        return page

    monkeypatch.setattr(web_fetch, "_fetch_plain", fake)


def good_page(text=LONG):
    return FetchedPage("https://example.com/p", "Plain", text, False)


async def test_a_good_plain_page_never_starts_the_browser(monkeypatch):
    browser_on(monkeypatch)
    fake = use(monkeypatch, FakeCrawler(ok_result()))
    plain_returns(monkeypatch, good_page())
    page = await fetch_page("https://example.com/p")
    assert page.engine == "http" and fake.calls == []


@pytest.mark.parametrize(
    "error",
    [FetchError("I could not find readable text on that page"), FetchError("status 403")],
)
async def test_the_browser_reads_what_plain_reading_could_not(monkeypatch, error):
    browser_on(monkeypatch)
    fake = use(monkeypatch, FakeCrawler(ok_result(text=LONG)))
    plain_returns(monkeypatch, error=error)
    page = await fetch_page("https://example.com/p")
    assert page.engine == "browser" and page.text.startswith("Real page text.")
    assert page.title == "Hello" and len(fake.calls) == 1


async def test_a_thin_plain_page_is_replaced_by_a_longer_browser_page(monkeypatch):
    browser_on(monkeypatch)
    use(monkeypatch, FakeCrawler(ok_result(text=LONG)))
    plain_returns(monkeypatch, good_page("Loading..."))
    page = await fetch_page("https://example.com/p")
    assert page.engine == "browser"


async def test_a_thin_plain_page_is_kept_when_the_browser_finds_less(monkeypatch):
    browser_on(monkeypatch)
    use(monkeypatch, FakeCrawler(ok_result(text="tiny")))
    plain_returns(monkeypatch, good_page("A short but real page."))
    page = await fetch_page("https://example.com/p")
    assert page.engine == "http" and page.text == "A short but real page."


async def test_when_both_fail_the_error_is_a_fetch_error(monkeypatch):
    browser_on(monkeypatch)
    use(monkeypatch, FakeCrawler(SimpleNamespace(success=False, status_code=403)))
    plain_returns(monkeypatch, error=FetchError("status 403"))
    with pytest.raises(FetchError, match="status 403"):
        await fetch_page("https://example.com/p")


async def test_a_browser_failure_keeps_a_short_plain_page(monkeypatch):
    browser_on(monkeypatch)
    use(monkeypatch, FakeCrawler(error=RuntimeError("crash")))
    plain_returns(monkeypatch, good_page("Short plain text."))
    assert (await fetch_page("https://example.com/p")).text == "Short plain text."


async def test_a_too_large_page_gets_no_second_try(monkeypatch):
    browser_on(monkeypatch)
    fake = use(monkeypatch, FakeCrawler(ok_result()))
    plain_returns(monkeypatch, error=PageTooLarge("the page is too large"))
    with pytest.raises(PageTooLarge):
        await fetch_page("https://example.com/p")
    assert fake.calls == []


async def test_an_unsafe_address_gets_no_second_try(monkeypatch):
    browser_on(monkeypatch)
    fake = use(monkeypatch, FakeCrawler(ok_result()))
    plain_returns(monkeypatch, error=UnsafeUrl("internal address"))
    with pytest.raises(UnsafeUrl):
        await fetch_page("http://localhost/")
    assert fake.calls == []


async def test_with_the_browser_switched_off_plain_errors_stay_plain(monkeypatch):
    browser_on(monkeypatch, False)
    fake = use(monkeypatch, FakeCrawler(ok_result()))
    plain_returns(monkeypatch, error=FetchError("status 403"))
    with pytest.raises(FetchError, match="status 403"):
        await fetch_page("https://example.com/p")
    assert fake.calls == []


def test_browser_options_pick_cdp_channel_or_own_chromium(monkeypatch):
    from types import SimpleNamespace

    def options(**settings):
        base = {"crawl_browser_cdp_url": "", "crawl_browser_channel": ""}
        monkeypatch.setattr(
            crawler, "get_settings", lambda: SimpleNamespace(**{**base, **settings})
        )
        return crawler._browser_options()

    own = options()
    assert own["headless"] is True and "cdp_url" not in own and "channel" not in own
    chrome = options(crawl_browser_channel=" chrome ")
    assert chrome["channel"] == "chrome" and chrome["chrome_channel"] == "chrome"
    brave = options(crawl_browser_cdp_url="http://127.0.0.1:9222", crawl_browser_channel="chrome")
    assert brave["browser_mode"] == "custom" and brave["cdp_url"] == "http://127.0.0.1:9222"
    assert "headless" not in brave and "channel" not in brave  # CDP wins over the channel
