import asyncio
import logging
from collections import defaultdict

from aiogram import Bot, F, Router
from aiogram.types import Message
from aiogram.utils.chat_action import ChatActionSender

from app.agent.runner import handle_message
from app.bot.formatting import reply_formatted
from app.bot.handlers.common import NOT_REGISTERED, user_from_message
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)

router = Router(name="messages")
router.message.filter(F.chat.type == "private")

# One message at a time per user, so two quick messages cannot mix the history.
_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


@router.message(F.text, ~F.text.startswith("/"))
async def on_text(message: Message, bot: Bot) -> None:
    if message.from_user is None or not message.text:
        return
    telegram_id = str(message.from_user.id)

    async with _locks[telegram_id]:
        async with SessionLocal() as session:
            user = await user_from_message(session, message)
            if user is None:
                await message.answer(NOT_REGISTERED)
                return
            async with ChatActionSender.typing(bot=bot, chat_id=message.chat.id):
                answer = await handle_message(session, user, message.text)
    await reply_formatted(message, answer)


@router.message(F.text.startswith("/"))
async def on_unknown_command(message: Message) -> None:
    await message.answer("I don't know that command. Use /help.")


@router.message()
async def on_other(message: Message) -> None:
    await message.answer("I can read text messages only for now.")
