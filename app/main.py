import asyncio

from app.bot.telegram import run_bot
from app.db.session import engine
from app.logging_setup import setup_logging


async def main() -> None:
    setup_logging()
    try:
        await run_bot()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
