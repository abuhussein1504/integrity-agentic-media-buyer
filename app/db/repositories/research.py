import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models import Customer, CustomerAccess, FindingDelivery, ResearchFinding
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


def _same_text(a: str, b: str) -> bool:
    return " ".join(a.split()).lower() == " ".join(b.split()).lower()


async def finding_unchanged(
    session: AsyncSession,
    user: CurrentUser,
    customer_id: uuid.UUID,
    source_url: str,
    summary: str,
) -> bool:
    """True when the newest saved finding for this page says the same as `summary`."""
    stmt = (
        select(ResearchFinding.summary)
        .where(
            ResearchFinding.tenant_id == user.tenant_id,
            ResearchFinding.customer_id == customer_id,
            ResearchFinding.source_url == source_url,
        )
        .order_by(ResearchFinding.created_at.desc())
        .limit(1)
    )
    latest = (await session.execute(stmt)).scalar_one_or_none()
    return latest is not None and _same_text(latest, summary)


async def recent_findings(
    session: AsyncSession,
    user: CurrentUser,
    customer_id: uuid.UUID | None = None,
    days: int = 7,
    limit: int = 20,
    only_new: bool = False,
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
    if only_new:
        delivered = select(FindingDelivery.finding_id).where(FindingDelivery.user_id == user.id)
        stmt = stmt.where(ResearchFinding.id.not_in(delivered))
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


async def mark_delivered(
    session: AsyncSession, user: CurrentUser, finding_ids: list[uuid.UUID]
) -> None:
    """Remember that these findings were shown to this user, so a later report skips them."""
    if not finding_ids:
        return
    stmt = (
        pg_insert(FindingDelivery)
        .values([{"user_id": user.id, "finding_id": fid} for fid in finding_ids])
        .on_conflict_do_nothing()
    )
    await session.execute(stmt)
