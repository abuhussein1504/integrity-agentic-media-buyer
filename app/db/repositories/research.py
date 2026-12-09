import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ResearchFinding
from app.security.identity import CurrentUser


async def add_finding(
    session: AsyncSession,
    user: CurrentUser,
    topic: str,
    summary: str,
    source_url: str,
    source_title: str | None,
    customer_id: uuid.UUID | None,
) -> ResearchFinding:
    finding = ResearchFinding(
        tenant_id=user.tenant_id,
        customer_id=customer_id,
        created_by_user_id=user.id,
        topic=topic,
        summary=summary,
        source_url=source_url,
        source_title=source_title,
        fetched_at=datetime.now(UTC),
    )
    session.add(finding)
    await session.flush()
    return finding


async def finding_exists(
    session: AsyncSession,
    user: CurrentUser,
    customer_id: uuid.UUID,
    source_url: str,
    hours: int = 12,
) -> bool:
    since = datetime.now(UTC) - timedelta(hours=hours)
    stmt = (
        select(ResearchFinding.id)
        .where(
            ResearchFinding.tenant_id == user.tenant_id,
            ResearchFinding.customer_id == customer_id,
            ResearchFinding.source_url == source_url,
            ResearchFinding.created_at > since,
        )
        .limit(1)
    )
    return (await session.execute(stmt)).first() is not None
