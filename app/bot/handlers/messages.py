import asyncio
import logging
from collections import defaultdict

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import FSInputFile, Message
from aiogram.utils.chat_action import ChatActionSender

from app.agent.deps import OutgoingFile
from app.agent.runner import handle_message
from app.bot.formatting import reply_formatted
from app.bot.handlers.common import NOT_REGISTERED, user_from_message
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)

router = Router(name="messages")
router.message.filter(F.chat.type == "private")

_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


@router.message(F.text, ~F.text.startswith("/"))
async def on_text(message: Message, bot: Bot) -> None:
    if message.from_user is None or not message.text:
        return
    telegram_id = str(message.from_user.id)

    files: list[OutgoingFile] = []
    async with _locks[telegram_id]:
        async with SessionLocal() as session:
            user = await user_from_message(session, message)
            if user is None:
                await message.answer(NOT_REGISTERED)
                return
            async with ChatActionSender.typing(bot=bot, chat_id=message.chat.id):
                answer = await handle_message(session, user, message.text, outbox=files)
    await reply_formatted(message, answer)
    for file in files:
        try:
            await message.answer_document(
                FSInputFile(file.path, filename=file.filename), caption=file.caption or None
            )
        except (TelegramAPIError, OSError):
            logger.exception("could not send file %s", file.filename)
            await message.answer("I made the file but could not send it. Please try again.")


@router.message(F.text.startswith("/"))
async def on_unknown_command(message: Message) -> None:
    await message.answer("I don't know that command. Use /help.")


@router.message()
async def on_other(message: Message) -> None:
    await message.answer("I can read text messages only for now.")
