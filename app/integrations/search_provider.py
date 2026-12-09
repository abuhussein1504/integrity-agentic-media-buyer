from dataclasses import dataclass

import httpx

from app.config import get_settings

TAVILY_URL = "https://api.tavily.com/search"


class SearchError(Exception):
    pass


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str


async def search(
    query: str,
    max_results: int,
    include_domains: list[str] | None = None,
    time_range: str | None = None,
) -> list[SearchResult]:
    """time_range can be day, week, month or year."""
    key = get_settings().search_api_key.get_secret_value()
    if not key:
        raise SearchError("SEARCH_API_KEY is empty")

    payload: dict = {"query": query, "max_results": max_results, "search_depth": "basic"}
    if include_domains:
        payload["include_domains"] = include_domains
    if time_range:
        payload["time_range"] = time_range
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(TAVILY_URL, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise SearchError(f"could not reach the search service: {type(exc).__name__}") from exc

    if response.status_code in (401, 403):
        raise SearchError("the search key was rejected")
    if response.status_code == 429:
        raise SearchError("the search limit was reached")
    if response.status_code >= 400:
        raise SearchError(f"the search failed with status {response.status_code}")

    results: list[SearchResult] = []
    for item in response.json().get("results", []):
        url = item.get("url")
        if not url:
            continue
        results.append(
            SearchResult(
                title=str(item.get("title") or "")[:200],
                url=url,
                snippet=str(item.get("content") or "")[:400],
            )
        )
    return results
