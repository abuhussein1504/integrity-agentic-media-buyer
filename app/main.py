import asyncio

from app.bot.telegram import run_bot
from app.config import get_settings
from app.db.session import engine
from app.integrations.crawler import close_crawler
from app.jobs.scheduler import build_scheduler
from app.logging_setup import setup_logging


async def main() -> None:
    setup_logging()
    factory = build_scheduler if get_settings().scheduler_enabled else None
    try:
        await run_bot(scheduler_factory=factory)
    finally:
        await close_crawler()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
