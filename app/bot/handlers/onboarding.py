import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message
from sqlalchemy.exc import IntegrityError

from app.bot.handlers.common import NOT_REGISTERED, user_from_message
from app.db.repositories.audit import log_action
from app.db.repositories.users import redeem_invite
from app.db.session import SessionLocal
from app.security.rate_limit import RateLimiter

logger = logging.getLogger(__name__)

router = Router(name="onboarding")
router.message.filter(F.chat.type == "private")

join_limiter = RateLimiter(max_events=5)  # 5 join attempts per minute per person
BAD_CODE = "That code is not valid. Please ask your team lead for a new one."


@router.message(Command("id"))
async def show_id(message: Message) -> None:
    if message.from_user:
        await message.answer(f"Your Telegram id is: {message.from_user.id}")


@router.message(CommandStart())
async def start(message: Message, command: CommandObject) -> None:
    code = (command.args or "").strip()[:64]
    if code:
        await _join(message, code)
        return
    async with SessionLocal() as session:
        user = await user_from_message(session, message)
    if user:
        await message.answer(f"Hi {user.full_name}! Send me a question, or use /help.")
    else:
        await message.answer("Welcome to Integrity Agentic Media Buyer.\n\n" + NOT_REGISTERED)


@router.message(Command("join"))
async def join(message: Message, command: CommandObject) -> None:
    code = (command.args or "").strip()[:64]
    if not code:
        await message.answer("Please send: /join YOUR_CODE")
        return
    await _join(message, code)


async def _join(message: Message, code: str) -> None:
    if message.from_user is None:
        return
    telegram_id = str(message.from_user.id)
    if not join_limiter.allow(telegram_id):
        await message.answer("Too many attempts. Please wait a minute and try again.")
        return

    name_parts = (message.from_user.first_name, message.from_user.last_name)
    full_name = " ".join(p for p in name_parts if p)
    try:
        async with SessionLocal() as session:
            user, result = await redeem_invite(session, code, telegram_id, full_name)
            if result == "ok" and user is not None:
                await log_action(session, user, "user.joined", details={"role": user.role})
            await session.commit()
    except IntegrityError:
        logger.exception("join failed for telegram id %s", telegram_id)
        await message.answer("Sorry, I could not add you. Please contact your team lead.")
        return

    if result == "ok" and user is not None:
        role = user.role.replace("_", " ")
        await message.answer(
            f"Welcome, {user.full_name}! You joined as {role}.\n\n"
            "Your team lead still needs to give you access to your clients. "
            "Use /help to see what I can do."
        )
    elif result == "already_registered" and user is not None:
        await message.answer(f"You are already registered, {user.full_name}.")
    else:
        await message.answer(BAD_CODE)
