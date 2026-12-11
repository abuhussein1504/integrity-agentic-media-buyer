import uuid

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
