from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.personas import RoleConfig
from app.security.identity import CurrentUser


@dataclass
class AgentDeps:
    session: AsyncSession
    user: CurrentUser
    role: RoleConfig
