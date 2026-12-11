import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Customer, CustomerAccess, ResearchFinding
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


async def recent_findings(
    session: AsyncSession,
    user: CurrentUser,
    customer_id: uuid.UUID | None = None,
    days: int = 7,
    limit: int = 20,
) -> list[tuple[ResearchFinding, str]]:
    """Saved findings from the last days, only for clients the user may access."""
    since = datetime.now(UTC) - timedelta(days=days)
    stmt = (
        select(ResearchFinding, Customer.name)
        .join(Customer, Customer.id == ResearchFinding.customer_id)
        .where(
            ResearchFinding.tenant_id == user.tenant_id,
            Customer.tenant_id == user.tenant_id,
            ResearchFinding.created_at > since,
        )
        .order_by(ResearchFinding.created_at.desc())
        .limit(limit)
    )
    if customer_id is not None:
        stmt = stmt.where(ResearchFinding.customer_id == customer_id)
    if not user.all_customers:
        stmt = stmt.join(CustomerAccess, CustomerAccess.customer_id == Customer.id).where(
            CustomerAccess.user_id == user.id
        )
    rows = (await session.execute(stmt)).all()
    return [(finding, name) for finding, name in rows]


async def finding_urls(session: AsyncSession, user: CurrentUser, customer_id: uuid.UUID) -> set[str]:
    """Source links already saved for one client (the caller checked access to the client)."""
    stmt = select(ResearchFinding.source_url).where(
        ResearchFinding.tenant_id == user.tenant_id,
        ResearchFinding.customer_id == customer_id,
    )
    return set((await session.execute(stmt)).scalars())
