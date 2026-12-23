import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ClientProfile
from app.security.identity import CurrentUser


async def upsert_profile(
    session: AsyncSession,
    user: CurrentUser,
    customer_id: uuid.UUID,
    about: str | None,
    sources: list[dict[str, Any]],
) -> None:
    """Save what research learned about a client. The caller checked access to the client.

    A research run that found nothing new only refreshes the date: it never erases what we
    already know.
    """
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": user.tenant_id,
        "customer_id": customer_id,
        "about": about,
        "sources": sources,
        "researched_at": now,
        "updated_by_user_id": user.id,
    }
    update: dict[str, Any] = {"researched_at": now, "updated_by_user_id": user.id}
    if about:
        update["about"] = about
    if sources:
        update["sources"] = sources
    stmt = (
        pg_insert(ClientProfile)
        .values(**values)
        .on_conflict_do_update(constraint="uq_profile_customer", set_=update)
    )
    await session.execute(stmt)


async def get_profiles(
    session: AsyncSession, user: CurrentUser, customer_ids: list[uuid.UUID]
) -> dict[uuid.UUID, ClientProfile]:
    if not customer_ids:
        return {}
    stmt = select(ClientProfile).where(
        ClientProfile.tenant_id == user.tenant_id, ClientProfile.customer_id.in_(customer_ids)
    )
    rows = await session.execute(stmt.execution_options(populate_existing=True))
    return {p.customer_id: p for p in rows.scalars()}
