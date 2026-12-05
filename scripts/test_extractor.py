import asyncio
import logging

from app.logging_setup import setup_logging
from app.memory.preferences import CATEGORY_HELP, extract_preferences

CASES = [
    "talk with me in a positive way and use only english with me",
    "Always send me short answers, and my working hours are 9 to 5",
    "Show me my clients",
    "Can you be more positive?",
]
PAUSE_SECONDS = 12


async def main() -> None:
    setup_logging()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    allowed = list(CATEGORY_HELP)
    for text in CASES:
        updates, _, _ = await extract_preferences(text, allowed, {})
        print(f"\n{text!r}\n  -> {[(u.category, u.value) for u in updates]}")
        await asyncio.sleep(PAUSE_SECONDS)


asyncio.run(main())
