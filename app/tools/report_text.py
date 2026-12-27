import re
import uuid
from collections.abc import Sequence

from app.db.models import ResearchFinding

TOTAL = 12
MAX_CLIENTS = 6
SUMMARY_CHARS = 200
NOTHING_NEW = "Nothing new since the last report."
FOOTER = "Only updates you have not seen before."

Groups = list[tuple[str, list[ResearchFinding]]]


def plain(text: str) -> str:
    """Remove markdown links: "[Python.org](https://python.org/)" becomes "Python.org"."""
    return re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text or "")


def shorten(text: str, limit: int) -> str:
    text = " ".join(plain(text).split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0] or text[:limit]
    return cut.rstrip(" ,.;:-") + "..."


def compact(
    rows: Sequence[tuple[ResearchFinding, str]],
    per_client: int | None = None,
    max_clients: int = MAX_CLIENTS,
) -> Groups:
    """Group newest-first rows by client: the clients with most news first.

    The findings are shared out evenly (about TOTAL in all): one client with news gets up to
    8, six clients get 2 each."""
    groups: dict[str, list[ResearchFinding]] = {}
    for finding, name in rows:
        groups.setdefault(name, []).append(finding)
    ordered = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0].lower()))[
        :max_clients
    ]
    if per_client is None:
        per_client = max(2, min(8, TOTAL // max(1, len(ordered))))
    return [(name, found[:per_client]) for name, found in ordered]


def finding_ids(groups: Groups) -> list[uuid.UUID]:
    return [f.id for _, found in groups for f in found]


def _title(finding: ResearchFinding, client: str) -> str:
    topic = " ".join((finding.topic or "").split())
    prefix = client + ": "
    return topic[len(prefix) :] if topic.lower().startswith(prefix.lower()) else topic


def waiting_line(waiting: int) -> str:
    return f"{waiting} more updates are waiting. Ask me for the report again to see them."


def format_report(groups: Groups, waiting: int = 0) -> str:
    """The plain report: client name on its own line, one short update per line with its link."""
    if not groups:
        return NOTHING_NEW
    blocks = []
    for client, found in sorted(groups, key=lambda item: item[0].lower()):
        lines = [f"{client}:"]
        for finding in found:
            lines.append(
                f"- {_title(finding, client)}: {shorten(finding.summary, 140)} {finding.source_url}"
            )
        blocks.append("\n".join(lines))
    text = "\n\n".join(blocks) + "\n\n" + FOOTER
    return text + "\n" + waiting_line(waiting) if waiting else text
