from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.users import get_current_user
from app.security.identity import CurrentUser

NOT_REGISTERED = (
    "I don't know you yet. Please ask your team lead for an invite code, "
    "then send: /join YOUR_CODE"
)


async def user_from_message(session: AsyncSession, message: Message) -> CurrentUser | None:
    if message.from_user is None:
        return None
    return await get_current_user(session, "telegram", str(message.from_user.id))
