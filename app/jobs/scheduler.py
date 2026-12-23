import logging
from datetime import UTC, datetime
from functools import partial

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]
from apscheduler.triggers.cron import CronTrigger  # type: ignore[import-untyped]

from app.bot.files import send_file
from app.bot.formatting import send_formatted
from app.db.session import SessionLocal
from app.jobs.runner import prepare_upcoming, run_due_schedules

logger = logging.getLogger(__name__)


async def tick(bot: Bot) -> None:
    try:
        await run_due_schedules(
            SessionLocal,
            datetime.now(UTC),
            partial(send_formatted, bot),
            send_file=partial(send_file, bot),
        )
    except Exception:
        logger.exception("scheduler tick failed")


async def prepare_tick() -> None:
    try:
        await prepare_upcoming(SessionLocal, datetime.now(UTC))
    except Exception:
        logger.exception("scheduler prepare tick failed")


def build_scheduler(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=UTC)
    # Sending starts 2 seconds into every minute, so a report for 14:00 arrives at 14:00.
    scheduler.add_job(
        tick,
        CronTrigger(second=2),
        args=[bot],
        id="due-schedules",
        max_instances=1,  # a slow report never overlaps the next tick
        coalesce=True,
        misfire_grace_time=30,
    )
    # Preparing (research + writing) is slow, so it has its own job and never delays sending.
    scheduler.add_job(
        prepare_tick,
        CronTrigger(second=30),
        id="prepare-schedules",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=30,
    )
    return scheduler
