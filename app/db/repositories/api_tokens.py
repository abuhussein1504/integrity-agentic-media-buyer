import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiToken, User
from app.db.repositories.users import get_current_user_by_id
from app.security.identity import CurrentUser

TOKEN_PREFIX = "imb_"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create_token(
    session: AsyncSession, user_id: uuid.UUID, name: str, days: int | None = 90
) -> str:
    """Make a token for a user and return it. This is the only time it can be read."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    session.add(
        ApiToken(
            user_id=user_id,
            name=name[:100],
            token_hash=hash_token(token),
            expires_at=datetime.now(UTC) + timedelta(days=days) if days else None,
        )
    )
    await session.flush()
    return token


async def user_for_token(session: AsyncSession, token: str) -> CurrentUser | None:
    """The user a valid token belongs to, with their CURRENT role. Expired, revoked or unknown
    tokens, and tokens of deactivated users, give None."""
    stmt = select(ApiToken).where(ApiToken.token_hash == hash_token(token))
    record = (await session.execute(stmt)).scalar_one_or_none()
    now = datetime.now(UTC)
    if record is None or record.revoked_at is not None:
        return None
    if record.expires_at is not None and record.expires_at <= now:
        return None
    user = await get_current_user_by_id(session, record.user_id)
    if user is None:
        return None
    record.last_used_at = now
    return user


async def revoke_user_tokens(session: AsyncSession, user_id: uuid.UUID) -> int:
    rows = (
        (
            await session.execute(
                select(ApiToken).where(ApiToken.user_id == user_id, ApiToken.revoked_at.is_(None))
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.revoked_at = datetime.now(UTC)
    await session.flush()
    return len(rows)


async def find_user_id(session: AsyncSession, full_name: str) -> uuid.UUID | None:
    stmt = select(User.id).where(User.full_name == full_name, User.is_active.is_(True))
    return (await session.execute(stmt)).scalars().first()
