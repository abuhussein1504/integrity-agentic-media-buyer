import uuid
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.personas import RoleConfig
from app.security.identity import CurrentUser


@dataclass
class AgentDeps:
    session: AsyncSession
    user: CurrentUser
    role: RoleConfig
    memories: dict[str, str] = field(default_factory=dict)
    seen_urls: set[str] = field(default_factory=set)  # sources found in this message
    research_customer_id: uuid.UUID | None = None  # set by code when research is about a client

    def audit_target(self) -> dict[str, str | None]:
        """Audit columns for web actions: the client being researched, if any."""
        if self.research_customer_id is None:
            return {"target_type": None, "target_id": None}
        return {"target_type": "customer", "target_id": str(self.research_customer_id)}