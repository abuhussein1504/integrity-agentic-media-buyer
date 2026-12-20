from collections.abc import Callable

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.bot.handlers import commands, messages, onboarding
from app.config import get_settings

MENU = [
    BotCommand(command="help", description="What I can do"),
    BotCommand(command="memory", description="Show saved preferences"),
    BotCommand(command="forget", description="Clear saved preferences"),
    BotCommand(command="new", description="Start a new conversation"),
    BotCommand(command="join", description="Join with an invite code"),
    BotCommand(command="id", description="Show your Telegram id"),
]


def build_bot() -> Bot:
    token = get_settings().telegram_bot_token.get_secret_value()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is empty. Put the BotFather token in .env")
    return Bot(token=token)


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(onboarding.router)
    dp.include_router(commands.router)
    dp.include_router(messages.router)
    return dp


async def run_bot(scheduler_factory: Callable[[Bot], AsyncIOScheduler] | None = None) -> None:
    bot = build_bot()
    dp = build_dispatcher()
    scheduler: AsyncIOScheduler | None = None
    try:
        await bot.set_my_commands(MENU)
        await bot.delete_webhook(drop_pending_updates=True)
        if scheduler_factory is not None:
            scheduler = scheduler_factory(bot)
            scheduler.start()
        await dp.start_polling(bot)
    finally:
        if scheduler is not None and scheduler.running:
            scheduler.shutdown(wait=False)
        await bot.session.close()
