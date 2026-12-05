from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, UserIdentity
from app.security.identity import CurrentUser


async def get_current_user(
    session: AsyncSession, provider: str, external_id: str
) -> CurrentUser | None:
    stmt = (
        select(User)
        .join(UserIdentity, UserIdentity.user_id == User.id)
        .where(
            UserIdentity.provider == provider,
            UserIdentity.external_id == external_id,
            User.is_active.is_(True),
        )
    )
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user is None:
        return None
    return CurrentUser(
        id=user.id, tenant_id=user.tenant_id, full_name=user.full_name, role=user.role
    )
