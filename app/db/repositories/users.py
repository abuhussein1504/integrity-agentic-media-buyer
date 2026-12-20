import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.personas import load_role
from app.db.models import Invite, User, UserIdentity
from app.db.models.user import ROLES
from app.security.identity import CurrentUser

logger = logging.getLogger(__name__)


def _to_current_user(user: User) -> CurrentUser | None:
    try:
        role = load_role(user.role)
    except FileNotFoundError:
        logger.warning("user %s has a role without a role.yaml: %s", user.id, user.role)
        return None
    return CurrentUser(
        id=user.id,
        tenant_id=user.tenant_id,
        full_name=user.full_name,
        role=user.role,
        all_customers=role.all_customers,
    )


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
    return _to_current_user(user) if user else None


async def get_current_user_by_id(session: AsyncSession, user_id: uuid.UUID) -> CurrentUser | None:
    """The user with their CURRENT role and status. Jobs use this, so a user who was
    deactivated or changed role after creating a schedule gets the new permissions."""
    stmt = select(User).where(User.id == user_id, User.is_active.is_(True))
    user = (await session.execute(stmt)).scalar_one_or_none()
    return _to_current_user(user) if user else None


async def get_telegram_id(session: AsyncSession, user_id: uuid.UUID) -> int | None:
    stmt = select(UserIdentity.external_id).where(
        UserIdentity.user_id == user_id, UserIdentity.provider == "telegram"
    )
    external_id = (await session.execute(stmt)).scalar_one_or_none()
    try:
        return int(external_id) if external_id is not None else None
    except ValueError:
        return None


async def create_invite(session: AsyncSession, tenant_id, role: str, hours: int) -> Invite:
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    invite = Invite(
        tenant_id=tenant_id,
        code=secrets.token_urlsafe(9),
        role=role,
        expires_at=datetime.now(UTC) + timedelta(hours=hours),
    )
    session.add(invite)
    await session.flush()
    return invite


async def redeem_invite(
    session: AsyncSession, code: str, external_id: str, full_name: str
) -> tuple[CurrentUser | None, str]:
    """Return (user, result). Result: ok, already_registered, invalid, used or expired."""
    existing = await get_current_user(session, "telegram", external_id)
    if existing is not None:
        return existing, "already_registered"

    invite = (
        await session.execute(select(Invite).where(Invite.code == code).with_for_update())
    ).scalar_one_or_none()
    if invite is None:
        return None, "invalid"
    if invite.used_at is not None:
        return None, "used"
    if invite.expires_at < datetime.now(UTC):
        return None, "expired"

    now = datetime.now(UTC)
    user = User(
        tenant_id=invite.tenant_id,
        full_name=(full_name.strip() or "Telegram user")[:200],
        role=invite.role,
    )
    session.add(user)
    await session.flush()
    session.add(UserIdentity(user_id=user.id, provider="telegram", external_id=external_id))
    invite.used_by_user_id = user.id
    invite.used_at = now
    await session.flush()
    return _to_current_user(user), "ok"
