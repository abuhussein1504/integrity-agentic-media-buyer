from typing import Any, Literal

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.db.models import Customer
from app.db.repositories import customers as customers_repo
from app.db.repositories import saved_reports as saved_repo
from app.documents.from_text import headings_of, parse_report_text
from app.documents.word import ReportSection
from app.tools.reports import NO_FILES, make_word_file

MAX_CHARS = 60_000
NOTHING_SAVED = (
    "There is no saved {what}{who}. Make it first (client_brief for a brief, the daily-report "
    "skill for a report), then call report_to_word again."
)


async def _accessible_by_heading(deps: AgentDeps, headings: list[str]) -> dict[str, Customer]:
    """Headings that are names of clients this user may still see (exact name, any case)."""
    found: dict[str, Customer] = {}
    for heading in headings:
        for customer in await customers_repo.find_customers(
            deps.session, deps.user, heading, limit=5
        ):
            if customer.name.lower() == heading.lower():
                found[heading] = customer
                break
    return found


def _base(section: ReportSection) -> str:
    return section.heading.split(" (continued)")[0]


async def convert_text(
    deps: AgentDeps,
    kind: Literal["report", "brief"],
    title: str,
    text: str,
    only_client: str | None = None,
    source_id: str | None = None,
) -> dict[str, Any]:
    """Make a Word file from report text (the sections are the 'Name:' blocks of the text).

    Used by the tool and by scheduled jobs. Clients the user can no longer see are left out.
    """
    if not deps.allow_files:
        return {"error": NO_FILES}
    sections = parse_report_text(text, "Brief" if kind == "brief" else "Report")
    every_name = headings_of(text)
    names = list(every_name)
    if only_client:
        wanted = only_client.strip().lower()
        names = [n for n in names if n.lower() == wanted]
        sections = [s for s in sections if _base(s).lower() == wanted]
    if not names or not sections:
        return {"error": "That text is not a report about clients, so there is nothing to convert."}
    if sum(len(s.heading) + sum(map(len, s.paragraphs + s.bullets)) for s in sections) > MAX_CHARS:
        return {"error": "That report is too long for one file."}

    allowed = await _accessible_by_heading(deps, names)
    if not allowed:
        return {"error": "No client in that report is available to you."}
    # Keep the clients the user may see, and any text before the first client name.
    keep = [s for s in sections if _base(s) in allowed or _base(s) not in every_name]
    customers = list({c.id: c for c in allowed.values()}.values())
    result = await make_word_file(
        deps,
        kind,
        customers,
        title,
        keep,
        extra_details={"from_saved_report": source_id} if source_id else None,
    )
    left_out = [n for n in names if n not in allowed]
    if left_out and result.get("created"):
        result["left_out"] = left_out
    return result


async def report_to_word(
    ctx: RunContext[AgentDeps],
    which: Literal["last", "report", "brief"] = "last",
    client: str | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    """Make a Word file from a report or brief that was already shown to the user.

    Call it ONLY when the user asks for Word, a document or a file ("give me this report in
    Word", "the last report as a file", "the brief of Nile Foods in Word"). Never for a normal
    report. The file is made from the saved text by code, so it is exactly what the user saw.

    Args:
        which: "report" for the last report, "brief" for the last brief, "last" for whichever
            was shown last.
        client: Only when the user wants ONE client's part of a saved report or brief.
        text: Only if the report was just written in this same answer and is not saved yet:
            the exact text. Leave empty otherwise.
    """
    deps = ctx.deps
    if not deps.allow_files:
        return {"error": NO_FILES}
    kind_filter = None if which == "last" else which
    who = f" for {client.strip()}" if client and client.strip() else ""

    if text and text.strip():
        names = headings_of(text)
        kind: Literal["report", "brief"] = "brief" if which == "brief" else "report"
        title = "Client brief" if kind == "brief" else "Client report"
        record = await saved_repo.save_report(deps.session, deps.user, kind, title, text, names)
    else:
        found = await saved_repo.latest_report(deps.session, deps.user, kind_filter, client)
        if found is None:
            what = {"report": "report", "brief": "brief"}.get(which, "report or brief")
            return {"error": NOTHING_SAVED.format(what=what, who=who)}
        record = found
    kind = "brief" if record.kind == "brief" else "report"
    return await convert_text(
        deps, kind, record.title, record.text, client if who else None, str(record.id)
    )
