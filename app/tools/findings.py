import uuid
from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.repositories import customers as customers_repo
from app.db.repositories import research as research_repo
from app.db.repositories.audit import log_action
from app.limits import get_limits
from app.security.url_safety import normalize_url

NOT_FOUND = "Client not found, or you do not have access to it."


async def save_finding(
    ctx: RunContext[AgentDeps],
    topic: str,
    summary: str,
    source_url: str,
    customer_id: str | None = None,
    source_title: str | None = None,
) -> dict[str, Any]:
    """Save one written finding with its source, when the user asks you to keep it.

    The source_url must be a link returned by a web tool in this conversation turn.
    Findings found by research_client are already saved automatically.

    Args:
        topic: Short title of the finding.
        summary: One to three sentences in your own words.
        source_url: The exact link where the information came from.
        customer_id: The "id" of the client from find_customer, only if the finding is
            about a client and research_client was not used. Leave it empty otherwise.
        source_title: The title of the source page, if known.
    """
    deps = ctx.deps
    max_summary = get_limits().finding_summary_max_chars
    topic, summary = topic.strip(), summary.strip()
    if not 0 < len(topic) <= 300:
        return {"error": "The topic must be between 1 and 300 characters."}
    if not 0 < len(summary) <= max_summary:
        return {"error": f"The summary must be between 1 and {max_summary} characters."}
    if normalize_url(source_url) not in deps.seen_urls:
        return {
            "error": "That source was not found in this turn. "
            "Search or read the page again first, then save it."
        }

    parsed_customer: uuid.UUID | None = None
    if customer_id:
        try:
            parsed_customer = uuid.UUID(customer_id)
        except ValueError:
            return {"error": NOT_FOUND}
        customer = await customers_repo.get_accessible_customer(
            deps.session, deps.user, parsed_customer
        )
        if customer is None:
            return {"error": NOT_FOUND}
    elif deps.research_customer_id is not None:
        parsed_customer = deps.research_customer_id

    finding = await research_repo.add_finding(
        deps.session,
        deps.user,
        topic,
        summary,
        source_url.strip()[:2000],
        (source_title or "").strip()[:500] or None,
        parsed_customer,
    )
    await log_action(
        deps.session,
        deps.user,
        "tool.save_finding",
        target_type="research_finding",
        target_id=str(finding.id),
        details={"customer": parsed_customer is not None},
    )
    return {"saved": True, "finding_id": str(finding.id)}
