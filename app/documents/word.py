import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from docx import Document
from docx.document import Document as DocumentType
from docx.enum.dml import MSO_THEME_COLOR
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from pydantic import BaseModel, Field

FOOTER_NOTE = (
    "Prepared from company data and saved public research. "
    "Check the sources before you share this with a client."
)
ARABIC = re.compile(r"[֐-ࣿיִ-﷿ﹰ-﻿]")
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class ReportSection(BaseModel):
    heading: str = Field(min_length=1, max_length=120)
    paragraphs: list[str] = Field(default_factory=list, max_length=10)
    bullets: list[str] = Field(default_factory=list, max_length=15)


class ReportSource(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=2000)


@dataclass
class ReportSpec:
    title: str
    kind_label: str
    client_name: str
    prepared_for: str
    day: date
    sections: list[ReportSection]
    sources: list[ReportSource] = field(default_factory=list)


def clean(text: str) -> str:
    """Word files cannot hold control characters; remove them instead of failing."""
    return CONTROL_CHARS.sub("", text).strip()


def _mark_rtl(paragraph: Paragraph) -> None:
    """Right-to-left paragraph and runs, for Arabic text."""
    properties = paragraph._p.get_or_add_pPr()
    bidi = OxmlElement("w:bidi")
    properties.insert_element_before(
        bidi, "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
        "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection",
        "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle",
        "w:rPr", "w:sectPr", "w:pPrChange",
    )  # fmt: skip
    for run in paragraph.runs:
        run._r.get_or_add_rPr().append(OxmlElement("w:rtl"))


def _add_text(paragraph: Paragraph, text: str) -> Paragraph:
    paragraph.add_run(text)
    if ARABIC.search(text):
        _mark_rtl(paragraph)
    return paragraph


def _add_link(paragraph: Paragraph, text: str, url: str) -> None:
    """A clickable link (python-docx has no helper for it)."""
    relation_id = paragraph.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relation_id)
    run = paragraph.add_run(text)
    run.font.underline = True
    run.font.color.theme_color = MSO_THEME_COLOR.HYPERLINK
    link.append(run._r)
    paragraph._p.append(link)


def build_document(spec: ReportSpec, template: Path | None = None) -> DocumentType:
    document = Document(str(template)) if template is not None and template.is_file() else Document()

    document.core_properties.title = clean(spec.title)
    document.core_properties.author = "Integrity Agentic Media Buyer"

    _add_text(document.add_paragraph(style="Title"), clean(spec.title))
    meta = f"{spec.kind_label}  |  Client: {spec.client_name}  |  {spec.day.isoformat()}"
    _add_text(document.add_paragraph(style="Subtitle"), clean(meta))
    document.add_paragraph(f"Prepared for: {clean(spec.prepared_for)}")

    for section in spec.sections:
        heading = document.add_heading(level=1)
        _add_text(heading, clean(section.heading))
        for text in section.paragraphs:
            if clean(text):
                _add_text(document.add_paragraph(), clean(text))
        for text in section.bullets:
            if clean(text):
                _add_text(document.add_paragraph(style="List Bullet"), clean(text))

    if spec.sources:
        document.add_heading("Sources", level=1)
        for source in spec.sources:
            paragraph = document.add_paragraph(style="List Number")
            _add_link(paragraph, clean(source.title) or source.url, source.url)

    footer = document.sections[0].footer.paragraphs[0]
    footer.text = FOOTER_NOTE
    return document


def write_report(spec: ReportSpec, path: Path, template: Path | None = None) -> int:
    """Write the file and return its size in bytes."""
    build_document(spec, template).save(str(path))
    return path.stat().st_size
