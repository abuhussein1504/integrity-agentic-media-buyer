from typing import Any

from app.agent.deps import AgentDeps
from app.db.models import Customer
from app.db.repositories import customers as customers_repo

NOT_FOUND = "Client not found, or you do not have access to it."


async def resolve_client(
    deps: AgentDeps, query: str
) -> tuple[Customer | None, dict[str, Any] | None]:
    """Return (client, None) or (None, error answer for the model).

    Only clients the user may access are searched, so "no access" and "does not exist"
    give the same answer.
    """
    query = query.strip()
    if not query:
        return None, {"error": "Please tell me which client."}
    found = await customers_repo.find_customers(deps.session, deps.user, query, limit=5)
    if not found:
        return None, {"error": NOT_FOUND}
    if len(found) == 1:
        return found[0], None
    lowered = query.lower()
    exact = [c for c in found if c.name.lower() == lowered or c.external_id.lower() == lowered]
    if len(exact) == 1:
        return exact[0], None
    return None, {
        "error": "Several clients match. Ask the user which one they mean.",
        "matches": [{"client_id": c.external_id, "name": c.name} for c in found],
    }
