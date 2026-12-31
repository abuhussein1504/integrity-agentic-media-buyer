import argparse
import asyncio

from app.integrations.crawler import close_crawler
from app.integrations.search_provider import search
from app.integrations.web_fetch import FetchError, fetch_page
from app.security.url_safety import UnsafeUrl


async def main(args: argparse.Namespace) -> None:
    if args.command == "search":
        for result in await search(args.value, 5):
            print(f"- {result.title}\n  {result.url}\n  {result.snippet[:120]}")
    else:
        try:
            page = await fetch_page(args.value)
            print(
                f"Title: {page.title}\nURL: {page.url}\nRead with: {page.engine}\nCut: {page.truncated}\n"
            )
            print(page.text[:800])
        except (UnsafeUrl, FetchError) as exc:
            print(f"BLOCKED OR FAILED: {exc}")
    await close_crawler()


parser = argparse.ArgumentParser()
sub = parser.add_subparsers(dest="command", required=True)
sub.add_parser("search").add_argument("value")
sub.add_parser("fetch").add_argument("value")
asyncio.run(main(parser.parse_args()))
