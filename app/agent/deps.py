import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.personas import RoleConfig
from app.security.identity import CurrentUser


@dataclass(frozen=True)
class OutgoingFile:
    """A file a tool made. The bot sends it to the user after the answer."""

    path: Path
    filename: str
    caption: str = ""


@dataclass
class AgentDeps:
    session: AsyncSession
    user: CurrentUser
    role: RoleConfig
    memories: dict[str, str] = field(default_factory=dict)
    seen_urls: set[str] = field(default_factory=set)
    snippets: dict[str, str] = field(default_factory=dict)
    research_customer_id: uuid.UUID | None = None
    outbox: list[OutgoingFile] = field(default_factory=list)
    allow_files: bool = True
    defer_delivery: bool = False
    pending_delivery: list[uuid.UUID] = field(default_factory=list)
    user_text: str = ""
    client_names: list[str] = field(default_factory=list)
    forced_reply: str | None = None
    save_reply_as: str | None = None

    def audit_target(self) -> dict[str, str | None]:
        """Audit columns for web actions: the client being researched, if any."""
        if self.research_customer_id is None:
            return {"target_type": None, "target_id": None}
        return {"target_type": "customer", "target_id": str(self.research_customer_id)}
