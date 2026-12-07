from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from app.bot.handlers.common import NOT_REGISTERED, user_from_message
from app.db.repositories import chat, memory
from app.db.repositories.audit import log_action
from app.db.session import SessionLocal

router = Router(name="commands")
router.message.filter(F.chat.type == "private")

HELP = (
    "I help you with your clients.\n\n"
    "Try:\n"
    "- Show me my clients\n"
    "- Tell me about <client name>\n\n"
    "You can also tell me how you like to work, for example: "
    "\"From now on keep answers short.\"\n\n"
    "Commands:\n"
    "/memory - show what I saved about how you like to work\n"
    "/forget - clear it\n"
    "/new - start a new conversation\n"
    "/id - show your Telegram id"
)


@router.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(HELP)


@router.message(Command("memory"))
async def memory_command(message: Message) -> None:
    async with SessionLocal() as session:
        user = await user_from_message(session, message)
        if user is None:
            await message.answer(NOT_REGISTERED)
            return
        saved = await memory.get_memories(session, user.id)
    if not saved:
        await message.answer(
            "I have nothing saved yet. Tell me how you like to work, "
            "for example: \"From now on keep answers short.\""
        )
        return
    lines = "\n".join(f"- {category}: {value}" for category, value in saved.items())
    await message.answer(f"What I saved about you:\n{lines}")


@router.message(Command("forget"))
async def forget_command(message: Message) -> None:
    async with SessionLocal() as session:
        user = await user_from_message(session, message)
        if user is None:
            await message.answer(NOT_REGISTERED)
            return
        await memory.clear_memories(session, user.id)
        await log_action(session, user, "memory.cleared")
        await session.commit()
    await message.answer("Done. I cleared your saved preferences.")


@router.message(Command("new"))
async def new_command(message: Message) -> None:
    async with SessionLocal() as session:
        user = await user_from_message(session, message)
        if user is None:
            await message.answer(NOT_REGISTERED)
            return
        await chat.start_new_conversation(session, user)
        await session.commit()
    await message.answer(
        "Started a new conversation. I will not use the earlier messages. "
        "Your saved preferences stay."
    )
