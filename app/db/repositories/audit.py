from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog, UsageLog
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


async def log_usage(
    session: AsyncSession,
    user: CurrentUser,
    model_name: str,
    input_tokens: int,
    output_tokens: int,
) -> None:
    session.add(
        UsageLog(
            tenant_id=user.tenant_id,
            user_id=user.id,
            model_name=model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
    )


async def recent_actions(session: AsyncSession, user: CurrentUser, limit: int = 50) -> list[AuditLog]:
    stmt = (
        select(AuditLog)
        .where(AuditLog.user_id == user.id, AuditLog.tenant_id == user.tenant_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars())
