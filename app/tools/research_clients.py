from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories import customers as customers_repo
from app.db.repositories import schedules as schedules_repo
from app.db.repositories.audit import log_action
from app.jobs.timing import RESEARCH
from app.tools.research_client import WEB_LIMIT, research_customer
from app.tools.resolve import resolve_client

BATCH = 3  # clients per call; each one uses about 5 to 8 of the 30 web calls per hour
MAX_NAMED = 10


async def research_clients(
    ctx: RunContext[AgentDeps], clients: list[str] | None = None, focus: str | None = None
) -> dict[str, Any]:
    """Research the latest public updates of SEVERAL clients (or all of them) in one go.

    Use it when the user wants a search, news or information about many clients ("search all my
    clients"). Up to 3 clients are researched right away. For more, it starts a background job:
    the clients are researched one after another within the hourly web limit, and the user gets
    a Telegram message when it is finished. Never call it again to "continue": the job
    continues alone. Always tell the user which clients are covered now and which are queued.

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

    if len(with_links) > BATCH:
        return await _start_background(deps, with_links, no_links, not_found, focus)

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

    if waiting:  # the hourly limit stopped it: a job continues alone after the limit resets
        return await _start_background(deps, waiting, no_links, not_found, focus, researched)

    return {
        "researched": researched,
        "still_waiting": [c.name for c in waiting],
        "no_links_saved": no_links,
        "not_found": not_found,
        "web_limit_reached": limit_reached,
        "note": (
            "Read the results with recent_findings or client_brief. If still_waiting is not "
            "empty, the hourly web limit stopped it: tell the user which clients are waiting "
            "and to ask again later. In your answer, list which clients were covered and which "
            "were not. Never present a partial result as complete."
        ),
    }


async def _start_background(
    deps: AgentDeps,
    with_links: list[Any],
    no_links: list[str],
    not_found: list[dict[str, str]],
    focus: str | None,
    researched: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    running = await schedules_repo.active_research(deps.session, deps.user)
    if running is not None:
        left = len((running.params or {}).get("pending") or [])
        return {
            "already_running": True,
            "clients_left": left,
            "note": "A research job is already running. Tell the user it is running in the "
            f"background ({left} clients left) and that they will get a message when it ends.",
        }
    start = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)
    params: dict[str, Any] = {
        "run_at": start.isoformat(),
        "pending": [str(c.id) for c in sorted(with_links, key=lambda c: c.name.lower())],
        "done": [
            {"name": item["client"], "saved": item["new_findings_saved"]}
            for item in researched or []
        ],
        "no_links": no_links,
        "focus": (focus or "").strip()[:100] or None,
        "attempt": 0,
    }
    schedule, _ = await schedules_repo.create_schedule(
        deps.session, deps.user, RESEARCH, start.strftime("%H:%M"), "UTC", params
    )
    await log_action(
        deps.session,
        deps.user,
        "tool.research_clients",
        target_type="schedule",
        target_id=str(schedule.id),
        details={"background": True, "clients": len(with_links)},
    )
    return {
        "started_in_background": True,
        "clients_researched_now": [item["client"] for item in researched or []],
        "clients_queued": [c.name for c in with_links],
        "no_links_saved": no_links,
        "not_found": not_found,
        "note": (
            "Tell the user: the research continues alone in the background, client by client, "
            "within the hourly web limit (it can take a few hours), and they get a message "
            "when it is finished. They do not need to ask again. List the queued clients and the ones without links. "
            "Do not call this tool again."
        ),
    }
