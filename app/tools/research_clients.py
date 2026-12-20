from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories import customers as customers_repo
from app.tools.research_client import WEB_LIMIT, research_customer
from app.tools.resolve import resolve_client

BATCH = 3  # clients per call; each one uses about 5 to 8 of the 30 web calls per hour
MAX_NAMED = 10


async def research_clients(
    ctx: RunContext[AgentDeps], clients: list[str] | None = None, focus: str | None = None
) -> dict[str, Any]:
    """Research the latest public updates of SEVERAL clients (or all of them) in one go.

    Use it when the user wants a search, news or a report about many clients. It researches
    up to 3 clients per call, saves what it finds, and tells you which clients are still
    waiting. If some are waiting, call it again with exactly those names. Then read the results
    with recent_findings. Always tell the user which clients were covered and which were not.

    Args:
        clients: Client names or ids. Leave empty for all the user's clients.
        focus: Optional topic, for example "new campaigns".
    """
    deps = ctx.deps
    wanted = [c for c in (clients or []) if c and c.strip()][:MAX_NAMED]

    not_found: list[dict[str, str]] = []
    if wanted:
        pool = {}
        for query in wanted:
            found, error = await resolve_client(deps, query)
            if found is None:
                not_found.append({"asked_for": query, "problem": (error or {}).get("error", "")})
            else:
                pool[found.id] = found
        customers = list(pool.values())
    else:
        customers = await customers_repo.find_customers(deps.session, deps.user, "", limit=50)

    with_links = [c for c in customers if any((c.web_links or {}).values())]
    no_links = [c.name for c in customers if c not in with_links]

    researched: list[dict[str, Any]] = []
    waiting = list(with_links)
    limit_reached = False
    for customer in with_links[:BATCH]:
        result = await research_customer(deps, customer, focus)
        if result.get("error") == WEB_LIMIT:
            limit_reached = True
            break
        waiting.remove(customer)
        researched.append(
            {
                "client": customer.name,
                "new_findings_saved": result["new_findings_saved"],
                "problems": result["problems"],
            }
        )
    deps.research_customer_id = None  # later audit rows are not about the last client

    return {
        "researched": researched,
        "still_waiting": [c.name for c in waiting],
        "no_links_saved": no_links,
        "not_found": not_found,
        "web_limit_reached": limit_reached,
        "note": (
            "Read the results with recent_findings. If still_waiting is not empty, call "
            "research_clients again with exactly those names (or tell the user the hourly web "
            "limit stopped it). In your answer, list which clients were covered and which were "
            "not. Never present a partial result as complete."
        ),
    }
