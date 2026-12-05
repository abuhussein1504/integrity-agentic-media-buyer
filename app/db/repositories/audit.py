from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog
from app.security.identity import CurrentUser


async def log_action(
    session: AsyncSession,
    user: CurrentUser,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            tenant_id=user.tenant_id,
            user_id=user.id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=details or {},
        )
    )
