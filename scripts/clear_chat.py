import asyncio
import sys

from sqlalchemy import delete, select

from app.db.models import Conversation, Message
from app.db.repositories.users import get_current_user
from app.db.session import SessionLocal, engine


async def main(telegram_id: str) -> None:
    async with SessionLocal() as session:
        user = await get_current_user(session, "telegram", telegram_id)
        if user is None:
            print("Unknown user.")
            return
        conversation_ids = select(Conversation.id).where(Conversation.user_id == user.id)
        await session.execute(delete(Message).where(Message.conversation_id.in_(conversation_ids)))
        await session.execute(delete(Conversation).where(Conversation.user_id == user.id))
        await session.commit()
        print(f"Chat history cleared for {user.full_name}.")
    await engine.dispose()


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "900000001"))
