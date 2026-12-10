import json
from typing import Any

import httpx
import pytest

from app.integrations import search_provider
from app.integrations.search_provider import SearchError, search
from tests.helpers import mock_httpx


class _Answer:
    def __init__(self, status: int = 200, body: dict[str, Any] | None = None) -> None:
        self.status = status
        self.body = body if body is not None else {"results": []}
        self.last_request: httpx.Request | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.last_request = request
        return httpx.Response(self.status, json=self.body)


def _answer(status: int = 200, body: dict[str, Any] | None = None) -> _Answer:
    return _Answer(status=status, body=body)


async def test_results_are_parsed_and_trimmed(monkeypatch):
    handler = _answer(
        body={
            "results": [
                {"title": "T" * 500, "url": "https://a.com/x", "content": "C" * 900},
                {"title": "No link", "content": "skipped"},
                {"url": "https://b.com", "title": None, "content": None},
            ]
        }
    )
    mock_httpx(monkeypatch, handler)
    results = await search("nile foods", 3)
    assert [r.url for r in results] == ["https://a.com/x", "https://b.com"]
    assert len(results[0].title) == 200
    assert len(results[0].snippet) == 400
    assert results[1].title == "" and results[1].snippet == ""


async def test_request_has_key_and_filters(monkeypatch):
    handler = _answer()
    mock_httpx(monkeypatch, handler)
    await search("q", 4, include_domains=["facebook.com"], time_range="month")
    assert handler.last_request is not None
    request = handler.last_request
    assert request.headers["authorization"] == "Bearer test-search-key"
    payload = json.loads(request.content)
    assert payload["query"] == "q"
    assert payload["max_results"] == 4
    assert payload["include_domains"] == ["facebook.com"]
    assert payload["time_range"] == "month"


async def test_optional_filters_are_left_out(monkeypatch):
    handler = _answer()
    mock_httpx(monkeypatch, handler)
    await search("q", 2)
    assert handler.last_request is not None
    payload = json.loads(handler.last_request.content)
    assert "include_domains" not in payload
    assert "time_range" not in payload


async def test_empty_key_is_an_error(monkeypatch):
    class NoKey:
        class search_api_key:
            @staticmethod
            def get_secret_value():
                return ""

    monkeypatch.setattr(search_provider, "get_settings", lambda: NoKey)
    with pytest.raises(SearchError, match="empty"):
        await search("q", 1)


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "rejected"),
        (403, "rejected"),
        (429, "limit"),
        (400, "status 400"),
        (500, "status 500"),
    ],
)
async def test_http_errors_become_safe_messages(monkeypatch, status, message):
    mock_httpx(monkeypatch, _answer(status))
    with pytest.raises(SearchError, match=message):
        await search("q", 1)


async def test_network_error_becomes_search_error(monkeypatch):
    def boom(request):
        raise httpx.ConnectError("no route")

    mock_httpx(monkeypatch, boom)
    with pytest.raises(SearchError, match="ConnectError"):
        await search("q", 1)
