import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SavedReport
from app.security.identity import CurrentUser

KEEP_PER_USER = 30  # older ones are removed, so the table does not grow forever
LOOK_BACK = 20


async def save_report(
    session: AsyncSession,
    user: CurrentUser,
    kind: str,
    title: str,
    text: str,
    client_names: list[str],
) -> SavedReport:
    """Keep the exact text of a report or brief the user was shown."""
    record = SavedReport(
        tenant_id=user.tenant_id,
        user_id=user.id,
        kind=kind,
        title=title[:200],
        client_names=client_names,
        text=text,
        # Set here, not by the database: now() is the same for a whole transaction, and one
        # answer can save two reports.
        created_at=datetime.now(UTC),
    )
    session.add(record)
    await session.flush()
    old = (
        select(SavedReport.id)
        .where(SavedReport.user_id == user.id, SavedReport.tenant_id == user.tenant_id)
        .order_by(SavedReport.created_at.desc(), SavedReport.id)
        .offset(KEEP_PER_USER)
    )
    await session.execute(delete(SavedReport).where(SavedReport.id.in_(old)))
    return record


async def latest_report(
    session: AsyncSession,
    user: CurrentUser,
    kind: str | None = None,
    client: str | None = None,
) -> SavedReport | None:
    """The newest saved report or brief of this user. Other people's reports are never seen."""
    stmt = (
        select(SavedReport)
        .where(SavedReport.user_id == user.id, SavedReport.tenant_id == user.tenant_id)
        .order_by(SavedReport.created_at.desc(), SavedReport.id)
        .limit(LOOK_BACK)
    )
    if kind is not None:
        stmt = stmt.where(SavedReport.kind == kind)
    wanted = (client or "").strip().lower()
    for record in (await session.execute(stmt)).scalars():
        if not wanted or wanted in [str(n).lower() for n in record.client_names]:
            return record
    return None


async def list_reports(
    session: AsyncSession, user: CurrentUser, kind: str | None = None, limit: int = 20
) -> list[SavedReport]:
    stmt = (
        select(SavedReport)
        .where(SavedReport.user_id == user.id, SavedReport.tenant_id == user.tenant_id)
        .order_by(SavedReport.created_at.desc(), SavedReport.id)
        .limit(limit)
    )
    if kind is not None:
        stmt = stmt.where(SavedReport.kind == kind)
    return list((await session.execute(stmt)).scalars())


async def get_report(
    session: AsyncSession, user: CurrentUser, report_id: uuid.UUID
) -> SavedReport | None:
    stmt = select(SavedReport).where(
        SavedReport.id == report_id,
        SavedReport.user_id == user.id,
        SavedReport.tenant_id == user.tenant_id,
    )
    return (await session.execute(stmt)).scalar_one_or_none()
