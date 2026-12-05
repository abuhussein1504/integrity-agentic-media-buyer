import asyncio
import sys

from sqlalchemy import delete

from app.db.models import UserMemory
from app.db.repositories.users import get_current_user
from app.db.session import SessionLocal, engine


async def main(telegram_id: str) -> None:
    async with SessionLocal() as session:
        user = await get_current_user(session, "telegram", telegram_id)
        if user is None:
            print("Unknown user.")
            return
        await session.execute(delete(UserMemory).where(UserMemory.user_id == user.id))
        await session.commit()
        print(f"Memories cleared for {user.full_name}.")
    await engine.dispose()


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "900000001"))
