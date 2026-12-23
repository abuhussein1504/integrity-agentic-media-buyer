import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.deps import AgentDeps
from app.agent.personas import load_role
from app.db.models import Customer, Schedule
from app.db.repositories import customers as customers_repo
from app.jobs.daily_report import ReportResult
from app.security.identity import CurrentUser
from app.tools.research_client import WEB_LIMIT, research_customer

logger = logging.getLogger(__name__)

RETRY_MINUTES = 20  # when the hourly web limit stops the job, try again later


async def _accessible(session: AsyncSession, user: CurrentUser, raw: str) -> Customer | None:
    try:
        return await customers_repo.get_accessible_customer(session, user, uuid.UUID(raw))
    except ValueError:
        return None


def summary_text(params: dict[str, Any]) -> str:
    done = params.get("done") or []
    if not done:
        return "The research stopped: none of the clients was available to research."
    lines = ["Research finished for your clients."]
    for item in done:
        saved = int(item["saved"])
        what = (
            f"{saved} new update{'s' if saved != 1 else ''} saved" if saved else "nothing new found"
        )
        lines.append(f"• {item['name']}: {what}")
    if params.get("no_links"):
        lines.append(
            "Not researched (no website or social link saved): "
            + ", ".join(params["no_links"])
            + "."
        )
    lines.append('Ask me for "a brief for all my clients" to see what we know.')
    return "\n".join(lines)


async def run_research_job(
    session: AsyncSession, user: CurrentUser, schedule: Schedule
) -> ReportResult:
    """Research the clients that are still waiting. Progress is saved after every client, so a
    restart never repeats finished work. Returns no text until the last client is done."""
    params: dict[str, Any] = dict(schedule.params or {})
    pending = [str(i) for i in params.get("pending") or []]
    done: list[dict[str, Any]] = list(params.get("done") or [])
    deps = AgentDeps(session=session, user=user, role=load_role(user.role), allow_files=False)

    for raw in list(pending):
        customer = await _accessible(session, user, raw)
        if customer is None:  # deleted, or the user lost access: skip it quietly
            pending.remove(raw)
            continue
        result = await research_customer(deps, customer, params.get("focus"))
        if result.get("error") == WEB_LIMIT:
            break
        pending.remove(raw)
        done.append({"name": customer.name, "saved": result["new_findings_saved"]})
        schedule.params = {**params, "pending": pending, "done": done}
        await session.commit()
    deps.research_customer_id = None

    params = {**params, "pending": pending, "done": done}
    params["attempt"] = int(params.get("attempt") or 0) + 1
    if pending:
        retry = datetime.now(UTC) + timedelta(minutes=RETRY_MINUTES)
        params["run_at"] = retry.isoformat()
        schedule.params = params
        return ReportResult(text="")
    schedule.params = params
    return ReportResult(text=summary_text(params))
