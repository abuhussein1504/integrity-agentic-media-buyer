import html
import re

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message

CHUNK_SIZE = 3500  # Telegram's limit is 4096 characters


def to_html(text: str) -> str:

    out = html.escape(text, quote=False)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out, flags=re.DOTALL)
    out = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", out)
    out = re.sub(r"^#{1,6}\s*(.+)$", r"<b>\1</b>", out, flags=re.MULTILINE)
    out = re.sub(r"^\s*[-*]\s+", "• ", out, flags=re.MULTILINE)
    return out


def split_text(text: str, limit: int = CHUNK_SIZE) -> list[str]:
    chunks: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n\n", 0, limit)
        if cut < limit // 2:
            cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks


async def reply_formatted(message: Message, text: str) -> None:
    if not text.strip():
        text = "I have no answer for that. Please try again."
    for chunk in split_text(text):
        try:
            await message.answer(to_html(chunk), parse_mode=ParseMode.HTML)
        except TelegramBadRequest:
            await message.answer(chunk, parse_mode=None)


async def send_formatted(bot: Bot, chat_id: int, text: str) -> None:
    """Send a message without an incoming message to reply to (scheduled jobs use this)."""
    if not text.strip():
        return
    for chunk in split_text(text):
        try:
            await bot.send_message(chat_id, to_html(chunk), parse_mode=ParseMode.HTML)
        except TelegramBadRequest:
            await bot.send_message(chat_id, chunk, parse_mode=None)
