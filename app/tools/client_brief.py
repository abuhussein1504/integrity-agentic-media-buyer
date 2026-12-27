import uuid
from datetime import datetime
from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.models import ClientProfile, Customer
from app.db.repositories import customers as customers_repo
from app.db.repositories import profiles as profiles_repo
from app.db.repositories import research as research_repo
from app.db.repositories import saved_reports as saved_repo
from app.db.repositories.audit import log_action
from app.tools.report_text import plain
from app.tools.resolve import resolve_client

MAX_NAMED = 10
MAX_ALL = 20  # one chat message should stay readable
FINDING_DAYS = 90
MAX_UPDATES = 3
MAX_CONTACTS = 2
MAX_INTERACTIONS = 3
NO_RESEARCH = "Public info: not researched yet. Ask me to research this client."
NO_LINKS = "Public info: no website or social link is saved for this client."
NOTE = (
    "Answer the user with the text field exactly as it is. Do not shorten it, reorder it or "
    "add facts. Do not make a Word file unless the user asked for one (then call "
    "report_to_word)."
)


def _day(value: datetime | None) -> str:
    return value.date().isoformat() if value else "unknown date"


def format_brief_entry(
    customer: Customer,
    contacts: list[Any],
    interactions: list[Any],
    profile: ClientProfile | None,
    updates: list[tuple[Any, str]],
) -> str:
    """One client's block: the name and a colon, then one bullet per fact. No model involved."""
    lines = [f"{customer.name}:"]
    first = f"Industry: {customer.industry or 'not recorded'} · Status: {customer.status}"
    lines.append(f"• {first}")
    if customer.notes:
        lines.append(f"• Notes: {customer.notes.strip()}")
    for contact in contacts[:MAX_CONTACTS]:
        who = contact.full_name + (f", {contact.job_title}" if contact.job_title else "")
        reach = ", ".join(x for x in (contact.email, contact.phone) if x)
        lines.append(f"• Contact: {who}" + (f" ({reach})" if reach else ""))
    for item in interactions[:MAX_INTERACTIONS]:
        lines.append(f"• {_day(item.occurred_at)} {item.kind}: {item.summary.strip()}")
    if not interactions:
        lines.append("• Recent contact: none recorded")

    if profile is not None and profile.about:
        lines.append(f"• About (from their website): {plain(profile.about)}")
    if profile is not None:
        lines.append(f"• Public info last researched: {_day(profile.researched_at)}")
        for finding, _name in updates[:MAX_UPDATES]:
            title = plain(finding.source_title or finding.topic)
            lines.append(
                f"• Public update: {title} ({_day(finding.fetched_at)}) {finding.source_url}"
            )
        if not updates:
            lines.append("• Public updates: none saved in the last 90 days")
    elif any((customer.web_links or {}).values()):
        lines.append(f"• {NO_RESEARCH}")
    else:
        lines.append(f"• {NO_LINKS}")
    return "\n".join(lines)


async def client_brief(
    ctx: RunContext[AgentDeps], clients: list[str] | None = None
) -> dict[str, Any]:
    """Make a brief about clients from our data and saved research. No web calls.

    Leave `clients` empty for a brief about ALL the user's clients (also when the user says
    "my clients", "all of them" or names nobody). Only give names when the user names clients.
    The brief is built by code, shows what we know about each client (details, contacts,
    interactions, website profile, saved public updates) and is saved, so the user can ask
    for it as a Word file later.

    Args:
        clients: Client names or ids, only when the user named some (up to 10).
    """
    deps = ctx.deps
    wanted = [c for c in (clients or []) if c and c.strip()]
    if len(wanted) > MAX_NAMED:
        return {"error": f"Choose at most {MAX_NAMED} clients, or leave the list empty for all."}

    if wanted:
        chosen: dict[uuid.UUID, Customer] = {}
        for query in wanted:
            found, error = await resolve_client(deps, query)
            if found is None:
                return error or {"error": "Client not found."}
            chosen[found.id] = found
        customers = sorted(chosen.values(), key=lambda c: c.name.lower())
    else:
        customers = await customers_repo.find_customers(
            deps.session, deps.user, "", limit=MAX_ALL + 1
        )
    if not customers:
        return {"error": "You have no clients to make a brief about."}
    more = len(customers) > MAX_ALL
    customers = customers[:MAX_ALL]

    profiles = await profiles_repo.get_profiles(deps.session, deps.user, [c.id for c in customers])
    blocks: list[str] = []
    for customer in customers:
        details = await customers_repo.get_customer_details(deps.session, deps.user, customer.id)
        if details is None:  # lost access a moment ago: leave it out
            continue
        updates = await research_repo.recent_findings(
            deps.session, deps.user, customer.id, FINDING_DAYS, limit=MAX_UPDATES
        )
        blocks.append(
            format_brief_entry(
                customer,
                details.contacts,
                details.interactions,
                profiles.get(customer.id),
                updates,
            )
        )
    names = [c.name for c in customers]
    text = "\n\n".join(blocks)
    title = f"Client brief: {names[0]}" if len(names) == 1 else "Client brief"
    await saved_repo.save_report(deps.session, deps.user, "brief", title, text, names)
    await log_action(
        deps.session,
        deps.user,
        "tool.client_brief",
        details={"clients": len(names), "named": bool(wanted)},
    )
    result: dict[str, Any] = {"text": text, "clients": names, "note": NOTE}
    if more:
        result["left_out"] = (
            f"Only the first {MAX_ALL} clients are shown. Ask for the others by name."
        )
    return result
