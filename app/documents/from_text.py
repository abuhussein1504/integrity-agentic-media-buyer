import re

from app.documents.word import ReportSection, clean

MAX_HEADING = 100
BULLET = re.compile(r"^\s*(?:[•\-\*–]|\d+[.)])\s+(.*)$")
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
HEADING_MARKS = re.compile(r"^[#\s]+|[\*_\s]+$|^\*+")
MAX_PARAGRAPHS = 10
MAX_BULLETS = 15


def _plain(line: str) -> str:
    """Remove chat formatting (bold marks, link markup) that Word would show as symbols."""
    line = LINK.sub(r"\1 (\2)", line)
    return clean(line.replace("**", "").replace("`", ""))


def _heading_of(line: str) -> str | None:
    """'Nile Foods:' (also '**Nile Foods:**' or '## Nile Foods:') gives 'Nile Foods'."""
    if BULLET.match(line):
        return None
    text = _plain(HEADING_MARKS.sub("", line.strip()))
    if not text.endswith(":") or len(text) > MAX_HEADING or "://" in text:
        return None
    return text[:-1].strip() or None


def parse_report_text(text: str, default_heading: str = "Report") -> list[ReportSection]:
    """Sections from a report: one per 'Name:' line, with its paragraphs and bullet points.

    A section that would hold too much continues in another section with the same heading.
    """
    sections: list[ReportSection] = []
    current: ReportSection | None = None

    def start(heading: str) -> ReportSection:
        section = ReportSection(heading=heading[:120] or default_heading)
        sections.append(section)
        return section

    for raw in text.replace("\r\n", "\n").split("\n"):
        if not raw.strip():
            continue
        heading = _heading_of(raw)
        if heading is not None:
            current = start(heading)
            continue
        bullet = BULLET.match(raw)
        line = _plain(bullet.group(1) if bullet else raw)
        if not line:
            continue
        if current is None:
            current = start(default_heading)
        target = current.bullets if bullet else current.paragraphs
        if len(target) >= (MAX_BULLETS if bullet else MAX_PARAGRAPHS):
            current = start(f"{current.heading[:100]} (continued)")
            target = current.bullets if bullet else current.paragraphs
        target.append(line)
    return sections


def headings_of(text: str) -> list[str]:
    """The 'Name:' lines of a report: the clients it is about."""
    found: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        heading = _heading_of(raw) if raw.strip() else None
        if heading and heading not in found:
            found.append(heading)
    return found
