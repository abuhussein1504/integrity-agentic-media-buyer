import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime


class ApprovalError(Exception):
    """The change is not covered by a valid approval. The message says why."""


@dataclass(frozen=True)
class ApprovalContract:
    plan_id: uuid.UUID
    plan_version: int
    before_hash: str  # hash of the page or setting as it was when the person approved
    approved_by: uuid.UUID
    approved_at: datetime
    expires_at: datetime | None = None


def content_hash(content: str) -> str:
    """The hash stored as `before_hash`. Line endings and trailing spaces do not change it."""
    normalized = "\n".join(line.rstrip() for line in content.replace("\r\n", "\n").split("\n"))
    return hashlib.sha256(normalized.strip().encode("utf-8")).hexdigest()


def verify_approval(
    contract: ApprovalContract | None,
    *,
    plan_id: uuid.UUID,
    current_plan_version: int,
    current_content: str,
    now: datetime | None = None,
) -> None:
    """Raise ApprovalError unless the approval still matches the plan and the target right now."""
    if contract is None:
        raise ApprovalError("there is no approval for this change")
    if contract.plan_id != plan_id:
        raise ApprovalError("the approval is for a different plan")
    if contract.plan_version != current_plan_version:
        raise ApprovalError("the plan changed after it was approved; it needs a new approval")
    if contract.expires_at is not None and (now or datetime.now(UTC)) >= contract.expires_at:
        raise ApprovalError("the approval has expired")
    if contract.before_hash != content_hash(current_content):
        raise ApprovalError("the target changed after it was approved; it needs a new approval")
