import uuid
from collections.abc import Sequence

from app.db.models import ResearchFinding

PER_CLIENT = 3
MAX_CLIENTS = 6
SUMMARY_CHARS = 200
NOTHING_NEW = "Nothing new since the last report."
FOOTER = "Only updates you have not seen before."

Groups = list[tuple[str, list[ResearchFinding]]]


def shorten(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0] or text[:limit]
    return cut.rstrip(" ,.;:-") + "..."


def compact(
    rows: Sequence[tuple[ResearchFinding, str]],
    per_client: int = PER_CLIENT,
    max_clients: int = MAX_CLIENTS,
) -> Groups:
    """Group newest-first rows by client: the clients with most news first, a few each."""
    groups: dict[str, list[ResearchFinding]] = {}
    for finding, name in rows:
        groups.setdefault(name, []).append(finding)
    ordered = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0].lower()))
    return [(name, found[:per_client]) for name, found in ordered[:max_clients]]


def finding_ids(groups: Groups) -> list[uuid.UUID]:
    return [f.id for _, found in groups for f in found]


def _title(finding: ResearchFinding, client: str) -> str:
    topic = " ".join((finding.topic or "").split())
    prefix = client + ": "
    return topic[len(prefix) :] if topic.lower().startswith(prefix.lower()) else topic


def format_report(groups: Groups) -> str:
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
    return "\n\n".join(blocks) + "\n\n" + FOOTER
