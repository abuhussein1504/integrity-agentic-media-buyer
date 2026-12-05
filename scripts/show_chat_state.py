import asyncio
import sys

from sqlalchemy import func, select

from app.db.models import AuditLog, Message, UsageLog, UserMemory
from app.db.repositories.users import get_current_user
from app.db.session import SessionLocal, engine


async def main(telegram_id: str) -> None:
    async with SessionLocal() as session:
        user = await get_current_user(session, "telegram", telegram_id)
        if user is None:
            print("Unknown user.")
            return

        print(f"--- Memories of {user.full_name}")
        rows = await session.execute(
            select(UserMemory.category, UserMemory.value).where(UserMemory.user_id == user.id)
        )
        for category, value in rows:
            print(f"{category}: {value}")

        print("\n--- Last 6 messages (all conversations)")
        from app.db.models import Conversation

        rows = await session.execute(
            select(Message.role, Message.content)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.user_id == user.id)
            .order_by(Message.created_at.desc())
            .limit(6)
        )
        for role, content in reversed(list(rows)):
            print(f"{role}: {content[:100]}")

        tokens = await session.execute(
            select(func.sum(UsageLog.input_tokens), func.sum(UsageLog.output_tokens)).where(
                UsageLog.user_id == user.id
            )
        )
        tin, tout = tokens.one()
        print(f"\n--- Tokens used: input={tin or 0}, output={tout or 0}")

        rows = await session.execute(
            select(AuditLog.action, func.count())
            .where(AuditLog.user_id == user.id)
            .group_by(AuditLog.action)
        )
        print("\n--- Tool calls")
        for action, count in rows:
            print(f"{action}: {count}")

    await engine.dispose()


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "900000001"))
