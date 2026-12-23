from aiogram import Bot
from aiogram.types import FSInputFile

from app.agent.deps import OutgoingFile


async def send_file(bot: Bot, chat_id: int, file: OutgoingFile) -> None:
    """Send a file without an incoming message to reply to (scheduled jobs use this)."""
    await bot.send_document(
        chat_id, FSInputFile(file.path, filename=file.filename), caption=file.caption or None
    )
