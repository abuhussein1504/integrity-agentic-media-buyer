import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.deps import AgentDeps
from app.agent.personas import load_role
from app.agent.runner import run_prompt
from app.db.models import Customer, Schedule
from app.db.repositories import chat, memory
from app.db.repositories import customers as customers_repo
from app.db.repositories import research as research_repo
from app.db.repositories import schedules as schedules_repo
from app.db.repositories.audit import log_action
from app.jobs.config import get_schedule_config
from app.jobs.timing import ONCE
from app.limits import get_limits
from app.security.identity import CurrentUser
from app.tools.report_text import NOTHING_NEW, compact, finding_ids, format_report
from app.tools.research_client import WEB_LIMIT, research_customer

logger = logging.getLogger(__name__)

PLAIN = "Write it as a normal message. Do not make any file."
PROMPT = "Prepare my daily report now. Use your daily-report skill. " + PLAIN


class ReportFailed(Exception):
    pass


@dataclass
class ReportResult:
    """The text to send, and the findings it shows (marked as shown only after sending)."""

    text: str
    finding_ids: list[uuid.UUID] = field(default_factory=list)


def _join_names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def make_prompt(schedule: Schedule, client_names: list[str] | None) -> str:
    what = "my report" if schedule.kind == ONCE else "my daily report"
    if client_names:
        label = "client" if len(client_names) == 1 else "clients"
        return (
            f"Prepare {what} now, about the {label} {_join_names(client_names)} ONLY. "
            "Use your daily-report skill. " + PLAIN
        )
    if schedule.kind == ONCE:
        return "Prepare my report now. Use your daily-report skill. " + PLAIN
    return PROMPT


def _has_links(customer: Customer) -> bool:
    return any((customer.web_links or {}).values())


async def _refresh_research(deps: AgentDeps, customers: list[Customer], focus: str | None) -> int:
    """Research the given clients (those with links). Returns how many were researched."""
    done = 0
    for customer in customers:
        if not _has_links(customer):
            continue
        try:
            result = await research_customer(deps, customer, focus)
        except Exception:
            logger.exception("report: research failed for client %s", customer.id)
            continue
        if result.get("error") == WEB_LIMIT:
            break  # the hourly web limit of this user is used up
        done += 1
    deps.research_customer_id = None  # later audit rows are about the report, not one client
    return done


async def _chosen_customers(
    session: AsyncSession, user: CurrentUser, schedule: Schedule, max_clients: int
) -> tuple[list[Customer], list[str] | None]:
    """The clients to research, and their names when the report is about chosen clients."""
    ids = schedules_repo.client_ids_of(schedule)
    if ids:
        chosen: list[Customer] = []
        for raw in ids:
            try:
                customer = await customers_repo.get_accessible_customer(
                    session, user, uuid.UUID(raw)
                )
            except ValueError:
                customer = None
            if customer is not None:  # a client that was deleted or lost access is left out
                chosen.append(customer)
        if not chosen:
            raise ReportFailed("the clients are no longer available to this user")
        chosen.sort(key=lambda c: c.name.lower())  # the same order every day
        return chosen[:max_clients], [c.name for c in chosen]
    found = await customers_repo.find_customers(session, user, "", limit=50)
    return [c for c in found if _has_links(c)][:max_clients], None


async def _plain_report(
    session: AsyncSession, user: CurrentUser, client_names: list[str] | None
) -> ReportResult:
    """The report written by code, used when the model fails: never fails for model limits."""
    rows = await research_repo.recent_findings(session, user, None, 7, limit=80, only_new=True)
    if client_names:
        rows = [row for row in rows if row[1] in set(client_names)]
    groups = compact(rows)
    waiting = len(rows) - sum(len(found) for _, found in groups)
    return ReportResult(
        text=format_report(groups, waiting) if groups else NOTHING_NEW,
        finding_ids=finding_ids(groups),
    )


async def build_daily_report(
    session: AsyncSession, user: CurrentUser, schedule: Schedule
) -> ReportResult:
    config = get_schedule_config()
    memories = await memory.get_memories(session, user.id)
    deps = AgentDeps(
        session=session,
        user=user,
        role=load_role(user.role),
        memories=memories,
        allow_files=False,
        defer_delivery=True,
    )

    customers, client_names = await _chosen_customers(
        session, user, schedule, config.daily_report_max_clients
    )
    focus = (memories.get("work_focus") or "").strip()[:100] or None
    researched = await _refresh_research(deps, customers, focus)

    prompt = make_prompt(schedule, client_names)
    rows = await research_repo.recent_findings(session, user, None, 7, limit=80, only_new=True)
    if client_names:
        rows = [row for row in rows if row[1] in set(client_names)]
    if not rows:  # nothing to write: no model call, so nothing to get wrong or to wait for
        answer, pending = NOTHING_NEW, []
    else:
        answer = await run_prompt(session, user, prompt, deps)
        pending = list(deps.pending_delivery)
    if answer is None:
        logger.warning("the model failed: sending the plain report written by code")
        plain = await _plain_report(session, user, client_names)
        answer, pending = plain.text, plain.finding_ids

    # Keep the report in the chat so the user can ask about it. The line in the user's role
    # is neutral: the real prompt names clients, and the model must not copy that later.
    limits = get_limits()
    conversation = await chat.get_or_create_conversation(
        session, user, limits.conversation_idle_hours
    )
    await chat.add_message(session, conversation, "user", "Send me my report.", datetime.now(UTC))
    await chat.add_message(session, conversation, "assistant", answer, datetime.now(UTC))
    details: dict[str, object] = {"clients_researched": researched, "kind": schedule.kind}
    if client_names:
        details["clients"] = client_names
    await log_action(
        session,
        user,
        "job.daily_report",
        target_type="schedule",
        target_id=str(schedule.id),
        details=details,
    )
    return ReportResult(text=answer, finding_ids=pending)
