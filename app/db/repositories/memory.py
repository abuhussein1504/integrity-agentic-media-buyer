import uuid

from sqlalchemy import func, select, delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import UserMemory


async def get_memories(session: AsyncSession, user_id: uuid.UUID) -> dict[str, str]:
    rows = await session.execute(
        select(UserMemory.category, UserMemory.value).where(UserMemory.user_id == user_id)
    )
    return {category: value for category, value in rows}


async def set_memory(
    session: AsyncSession, user_id: uuid.UUID, category: str, value: str
) -> None:
    stmt = insert(UserMemory).values(user_id=user_id, category=category, value=value)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_memory_user_category",
        set_={"value": stmt.excluded.value, "updated_at": func.now()},
    )
    await session.execute(stmt)


async def clear_memories(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(delete(UserMemory).where(UserMemory.user_id == user_id))

