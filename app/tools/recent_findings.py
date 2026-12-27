from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories import customers as customers_repo
from app.db.repositories import research as research_repo
from app.db.repositories.audit import log_action
from app.security.guards import UNTRUSTED_NOTE
from app.tools.named import client_named
from app.tools.report_text import SUMMARY_CHARS, compact, finding_ids, shorten

NOT_FOUND = "Client not found, or you do not have access to it."


async def recent_findings(
    ctx: RunContext[AgentDeps],
    client: str | None = None,
    days: int = 7,
    only_new: bool = False,
) -> dict[str, Any]:
    """Read research findings that were ALREADY saved, without any web call.

    Use it for client briefs and daily reports. For fresh news use research_client.

    Args:
        client: Client name or client id. Leave empty for all clients the user can access.
        days: How many past days to look at, from 1 to 90.
        only_new: True for reports of "what is new": leaves out findings this user was
            already shown, and remembers the ones returned now.
    """
    deps = ctx.deps
    days = max(1, min(days, 90))

    if client and not client_named(deps, client):
        client = None  # the user did not name a client in this message: all clients
    customer_id = None
    target: dict[str, str | None] = {"target_type": None, "target_id": None}
    if client and client.strip():
        query = client.strip()
        found = await customers_repo.find_customers(deps.session, deps.user, query, limit=5)
        if not found:
            return {"error": NOT_FOUND}
        exact = [
            c
            for c in found
            if c.name.lower() == query.lower() or c.external_id.lower() == query.lower()
        ]
        chosen = found[0] if len(found) == 1 else (exact[0] if len(exact) == 1 else None)
        if chosen is None:
            return {
                "error": "Several clients match. Ask the user which one they mean.",
                "matches": [{"client_id": c.external_id, "name": c.name} for c in found],
            }
        customer_id = chosen.id
        target = {"target_type": "customer", "target_id": str(chosen.id)}

    rows = await research_repo.recent_findings(
        deps.session, deps.user, customer_id, days, limit=80, only_new=only_new
    )
    # A few findings per client: one model request may not be bigger than the provider allows.
    groups = compact(rows)
    shown = [(f, name) for name, found in groups for f in found]
    waiting = len(rows) - len(shown)
    if only_new:
        ids = finding_ids(groups)
        if shown:
            deps.save_reply_as = "report"  # the answer is a report: keep it for "give it in Word"
        # A scheduled job marks them itself, after the message was really sent.
        if deps.defer_delivery:
            deps.pending_delivery.extend(ids)
        else:
            await research_repo.mark_delivered(deps.session, deps.user, ids)
    await log_action(
        deps.session,
        deps.user,
        "tool.recent_findings",
        details={"days": days, "results": len(shown)} | ({"only_new": True} if only_new else {}),
        **target,
    )
    return {
        "note": UNTRUSTED_NOTE,
        "days": days,
        "count": len(shown),
        "more_waiting": waiting,
        "findings": [
            {
                "client": name,
                "topic": f.topic,
                "summary": shorten(f.summary, SUMMARY_CHARS),
                "source_url": f.source_url,
                "saved_on": f.created_at.date().isoformat(),
            }
            for f, name in shown
        ],
    }
