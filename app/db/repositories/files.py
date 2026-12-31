import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import File
from app.security.identity import CurrentUser


async def add_file(
    session: AsyncSession,
    user: CurrentUser,
    customer_id: uuid.UUID | None,
    kind: str,
    filename: str,
    storage_path: str,
    size_bytes: int,
    file_id: uuid.UUID | None = None,
) -> File:
    """Record a file the app made for this user. The bytes live on disk, not in the database."""
    record = File(
        tenant_id=user.tenant_id,
        owner_user_id=user.id,
        customer_id=customer_id,
        kind=kind,
        filename=filename,
        storage_path=storage_path,
        size_bytes=size_bytes,
    )
    if file_id is not None:
        record.id = file_id
    session.add(record)
    await session.flush()
    return record


async def list_files(session: AsyncSession, user: CurrentUser, limit: int = 20) -> list[File]:
    stmt = (
        select(File)
        .where(File.owner_user_id == user.id, File.tenant_id == user.tenant_id)
        .order_by(File.created_at.desc())
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars())


async def get_file(session: AsyncSession, user: CurrentUser, file_id: uuid.UUID) -> File | None:
    stmt = select(File).where(
        File.id == file_id, File.owner_user_id == user.id, File.tenant_id == user.tenant_id
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def files_by_path(
    session: AsyncSession, user: CurrentUser, paths: list[str]
) -> dict[str, File]:
    if not paths:
        return {}
    stmt = select(File).where(
        File.owner_user_id == user.id,
        File.tenant_id == user.tenant_id,
        File.storage_path.in_(paths),
    )
    return {f.storage_path: f for f in (await session.execute(stmt)).scalars()}
