from collections.abc import Callable

import httpx
import pytest

from app.integrations import web_fetch
from app.integrations.web_fetch import FetchError, _extract, fetch_page
from app.limits import Limits
from app.security.url_safety import UnsafeUrl
from tests.helpers import mock_httpx

HTML = """<html><head><title>Nile Foods news</title></head><body>
<article><h1>New factory</h1><p>Nile Foods opened a new factory in Giza this week.</p>
<p>The company expects to hire two hundred people.</p></article></body></html>"""


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    """Skip the real DNS check; the URL safety rules have their own tests."""

    async def allow(url: str) -> str:
        return url

    monkeypatch.setattr(web_fetch, "check_url", allow)


def page(
    body: str | bytes = HTML,
    content_type: str = "text/html; charset=utf-8",
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            content=body.encode() if isinstance(body, str) else body,
            headers={"content-type": content_type, **(headers or {})},
        )

    return handler


async def test_html_page_is_turned_into_text(monkeypatch):
    mock_httpx(monkeypatch, page())
    result = await fetch_page("https://example.com/news")
    assert result.url == "https://example.com/news"
    assert result.title in {"Nile Foods news", "New factory"}  # trafilatura picks one of them
    assert "new factory in Giza" in result.text
    assert result.truncated is False


async def test_plain_text_is_returned_as_is(monkeypatch):
    mock_httpx(monkeypatch, page("line one\n\n  line two  ", "text/plain"))
    result = await fetch_page("https://example.com/a.txt")
    assert result.text == "line one\nline two"
    assert result.title == ""


async def test_long_text_is_cut(monkeypatch):
    monkeypatch.setattr(web_fetch, "get_limits", lambda: Limits(web_page_max_chars=20))
    mock_httpx(monkeypatch, page("x" * 100, "text/plain"))
    result = await fetch_page("https://example.com/a.txt")
    assert len(result.text) == 20
    assert result.truncated is True


async def test_redirect_is_followed_and_final_url_returned(monkeypatch):
    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(302, headers={"location": "/new"})
        return page()(request)

    mock_httpx(monkeypatch, handler)
    result = await fetch_page("https://example.com/old")
    assert result.url == "https://example.com/new"


async def test_every_redirect_target_is_checked(monkeypatch):
    checked = []

    async def check(url: str) -> str:
        checked.append(url)
        if "evil" in url:
            raise UnsafeUrl("blocked")
        return url

    monkeypatch.setattr(web_fetch, "check_url", check)
    mock_httpx(
        monkeypatch,
        lambda request: httpx.Response(302, headers={"location": "http://evil.internal/x"}),
    )
    with pytest.raises(UnsafeUrl):
        await fetch_page("https://example.com/start")
    assert checked == ["https://example.com/start", "http://evil.internal/x"]


async def test_redirect_without_location_is_an_error(monkeypatch):
    mock_httpx(monkeypatch, lambda request: httpx.Response(302))
    with pytest.raises(FetchError, match="broken redirect"):
        await fetch_page("https://example.com/")


async def test_redirect_loop_stops(monkeypatch):
    mock_httpx(monkeypatch, lambda r: httpx.Response(302, headers={"location": "/again"}))
    with pytest.raises(FetchError, match="too many redirects"):
        await fetch_page("https://example.com/")


async def test_error_status_is_reported(monkeypatch):
    mock_httpx(monkeypatch, page(status=404))
    with pytest.raises(FetchError, match="status 404"):
        await fetch_page("https://example.com/missing")


async def test_other_content_types_are_refused(monkeypatch):
    mock_httpx(monkeypatch, page(b"%PDF", "application/pdf"))
    with pytest.raises(FetchError, match="unsupported content type: application/pdf"):
        await fetch_page("https://example.com/file.pdf")


async def test_missing_content_type_is_refused(monkeypatch):
    def handler(request):
        return httpx.Response(200, content=b"data")

    mock_httpx(monkeypatch, handler)
    with pytest.raises(FetchError, match="unknown"):
        await fetch_page("https://example.com/")


async def test_large_pages_are_refused(monkeypatch):
    monkeypatch.setattr(web_fetch, "get_limits", lambda: Limits(fetch_max_bytes=50))
    mock_httpx(monkeypatch, page("y" * 500, "text/plain"))
    with pytest.raises(FetchError, match="too large"):
        await fetch_page("https://example.com/")


async def test_page_without_readable_text_is_an_error(monkeypatch):
    mock_httpx(monkeypatch, page("<html><body></body></html>"))
    with pytest.raises(FetchError, match="readable text"):
        await fetch_page("https://example.com/")


async def test_network_errors_are_turned_into_fetch_errors(monkeypatch):
    def boom(request):
        raise httpx.ConnectError("refused")

    mock_httpx(monkeypatch, boom)
    with pytest.raises(FetchError, match="ConnectError"):
        await fetch_page("https://example.com/")


async def test_slow_sites_time_out(monkeypatch):
    async def slow(url):
        raise TimeoutError

    monkeypatch.setattr(web_fetch, "_download", slow)
    with pytest.raises(FetchError, match="too long"):
        await fetch_page("https://example.com/")


async def test_unsafe_link_is_not_fetched(monkeypatch):
    async def refuse(url):
        raise UnsafeUrl("blocked")

    monkeypatch.setattr(web_fetch, "check_url", refuse)
    with pytest.raises(UnsafeUrl):
        await fetch_page("http://localhost/admin")


def test_extract_cleans_blank_lines():
    text, title, truncated = _extract("a\n\n   \n b ", "text/plain", 100)
    assert (text, title, truncated) == ("a\nb", "", False)


async def test_unknown_text_encoding_falls_back_to_utf8(monkeypatch):
    mock_httpx(monkeypatch, page("caf\u00e9 au lait", "text/plain"))
    monkeypatch.setattr(httpx.Response, "encoding", property(lambda self: "no-such-codec"))
    result = await fetch_page("https://example.com/a.txt")
    assert result.text == "caf\u00e9 au lait"
