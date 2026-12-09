import uuid
from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories import customers as repo
from app.db.repositories.audit import log_action

NOT_FOUND = "Client not found, or you do not have access to it."


async def find_customer(ctx: RunContext[AgentDeps], query: str) -> list[dict[str, str]]:
    """Find clients by name or client id (for example "C002").

    Returns only clients this user may see. Use an empty string to list all of them.

    Args:
        query: Part of the client name, or the exact client id.
    """
    deps = ctx.deps
    found = await repo.find_customers(deps.session, deps.user, query)
    await log_action(
        deps.session, deps.user, "tool.find_customer", details={"query": query, "count": len(found)}
    )
    return [
        {
            "id": str(c.id),
            "client_id": c.external_id,
            "name": c.name,
            "industry": c.industry or "",
            "status": c.status,
        }
        for c in found
    ]


async def get_customer(ctx: RunContext[AgentDeps], customer_id: str) -> dict[str, Any]:
    """Get full details of one client: notes, contacts and recent interactions.

    Use the "id" value returned by find_customer.

    Args:
        customer_id: The "id" of the client (a UUID) from find_customer.
    """
    deps = ctx.deps
    try:
        parsed = uuid.UUID(customer_id)
    except ValueError:
        return {"error": NOT_FOUND}

    details = await repo.get_customer_details(deps.session, deps.user, parsed)
    await log_action(
        deps.session,
        deps.user,
        "tool.get_customer",
        target_type="customer",
        target_id=customer_id,
        details={"allowed": details is not None},
    )
    if details is None:
        return {"error": NOT_FOUND}

    c = details.customer
    return {
        "name": c.name,
        "client_id": c.external_id,
        "industry": c.industry,
        "status": c.status,
        "notes": c.notes,
        "web_links": c.web_links,
        "contacts": [
            {"name": x.full_name, "job_title": x.job_title, "email": x.email, "phone": x.phone}
            for x in details.contacts
        ],
        "recent_interactions": [
            {"date": i.occurred_at.date().isoformat(), "kind": i.kind, "summary": i.summary}
            for i in details.interactions
        ],
    }
