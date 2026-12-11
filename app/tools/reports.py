import asyncio
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps, OutgoingFile
from app.db.repositories import files as files_repo
from app.db.repositories import research as research_repo
from app.db.repositories.audit import log_action
from app.documents.storage import display_filename, report_path
from app.documents.word import ReportSection, ReportSource, ReportSpec, clean, write_report
from app.security.rate_limit import report_limiter
from app.security.url_safety import normalize_url
from app.tools.resolve import resolve_client

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"
MAX_SECTIONS = 12
MAX_SOURCES = 20
MAX_TOTAL_CHARS = 20_000
REPORT_LIMIT = "The hourly report limit was reached. Please try again later."

# kind -> (label shown in the file, value stored in files.kind and used as template name)
KINDS = {
    "brief": ("Client brief", "client_brief"),
    "research_report": ("Research report", "research_report"),
}


def _text_size(sections: list[ReportSection], title: str) -> int:
    total = len(title)
    for section in sections:
        total += len(section.heading)
        total += sum(len(t) for t in section.paragraphs)
        total += sum(len(t) for t in section.bullets)
    return total


async def build_report(
    ctx: RunContext[AgentDeps],
    kind: Literal["brief", "research_report"],
    client: str,
    title: str,
    sections: list[ReportSection],
    sources: list[ReportSource] | None = None,
) -> dict[str, Any]:
    """Make a Word file about one client and send it to the user.

    Call it only when the user wants a file, a Word document or a report, after you
    collected the facts with get_customer, recent_findings or research_client.
    Write the content yourself from those facts only. Do not paste the file content in
    your answer afterwards; the file is sent automatically.

    Args:
        kind: "brief" for a client brief, "research_report" for research results.
        client: The client name or client id.
        title: Title of the document, up to 150 characters.
        sections: 1 to 12 sections. Each has a heading, short paragraphs and bullet points.
        sources: Links used. Only links you got from web tools or recent_findings are accepted.
    """
    deps = ctx.deps
    sources = sources or []
    title = clean(title)[:150]
    if not title:
        return {"error": "The report needs a title."}
    if not 1 <= len(sections) <= MAX_SECTIONS:
        return {"error": f"Use between 1 and {MAX_SECTIONS} sections."}
    if len(sources) > MAX_SOURCES:
        return {"error": f"Use at most {MAX_SOURCES} sources."}
    if _text_size(sections, title) > MAX_TOTAL_CHARS:
        return {"error": f"The report is too long. Keep it under {MAX_TOTAL_CHARS} characters."}

    customer, error = await resolve_client(deps, client)
    if customer is None:
        return error or {"error": "Client not found."}

    # Sources must come from this conversation or from research already saved for the client.
    allowed = {normalize_url(url) for url in deps.seen_urls}
    allowed |= {
        normalize_url(url)
        for url in await research_repo.finding_urls(deps.session, deps.user, customer.id)
    }
    unknown = [s.url for s in sources if normalize_url(s.url) not in allowed]
    if unknown:
        return {
            "error": "These sources were not found in this conversation or in saved research. "
            "Remove them or search again first.",
            "sources_not_found": unknown,
        }

    if not report_limiter.allow(str(deps.user.id)):
        return {"error": REPORT_LIMIT}

    label, file_kind = KINDS[kind]
    now = datetime.now(UTC)
    spec = ReportSpec(
        title=title,
        kind_label=label,
        client_name=customer.name,
        prepared_for=deps.user.full_name,
        day=now.date(),
        sections=sections,
        sources=sources,
    )
    file_id = uuid.uuid4()
    path = report_path(deps.user.tenant_id, file_id)
    template = TEMPLATES_DIR / f"{file_kind}.docx"
    try:
        size = await asyncio.to_thread(write_report, spec, path, template)
    except OSError:
        logger.exception("could not write report file")
        path.unlink(missing_ok=True)
        return {"error": "I could not create the file right now."}

    filename = display_filename(file_kind, customer.name, now.date())
    record = await files_repo.add_file(
        deps.session, deps.user, customer.id, file_kind, filename, str(path), size, file_id
    )
    await log_action(
        deps.session,
        deps.user,
        "tool.build_report",
        target_type="customer",
        target_id=str(customer.id),
        details={
            "file_id": str(record.id),
            "kind": file_kind,
            "sections": len(sections),
            "sources": len(sources),
        },
    )
    deps.outbox.append(OutgoingFile(path=path, filename=filename, caption=title[:200]))
    return {
        "created": True,
        "file_id": str(record.id),
        "filename": filename,
        "note": "The file is sent to the user automatically after your answer. "
        "Say so in one sentence and add a short summary. Do not paste the whole content.",
    }
