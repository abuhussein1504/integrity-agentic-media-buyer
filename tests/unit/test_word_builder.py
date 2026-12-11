from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.ns import qn

from app.documents.word import (
    FOOTER_NOTE,
    ReportSection,
    ReportSource,
    ReportSpec,
    build_document,
    clean,
    write_report,
)


def make_spec(**changes: Any) -> ReportSpec:
    spec = ReportSpec(
        title="Nile Foods brief",
        kind_label="Client brief",
        client_name="Nile Foods",
        prepared_for="Sara Demo",
        day=date(2026, 12, 10),
        sections=[
            ReportSection(
                heading="Who they are",
                paragraphs=["Food and beverage company."],
                bullets=["Active client", "Wants more reach in Egypt"],
            ),
            ReportSection(heading="Next steps", bullets=["Call about the budget"]),
        ],
        sources=[ReportSource(title="Nile site", url="https://nile.example/news")],
    )
    return replace(spec, **changes)


def reopen(tmp_path: Path, spec: ReportSpec, template: Path | None = None):
    path = tmp_path / "out.docx"
    size = write_report(spec, path, template)
    assert size == path.stat().st_size > 0
    return Document(str(path))


def styles_and_text(document) -> list[tuple[str, str]]:
    return [(p.style.name if p.style else "", p.text) for p in document.paragraphs]


def test_the_file_opens_and_has_the_expected_parts(tmp_path):
    items = styles_and_text(reopen(tmp_path, make_spec()))
    assert ("Title", "Nile Foods brief") in items
    assert ("Subtitle", "Client brief  |  Client: Nile Foods  |  2026-12-10") in items
    assert ("Normal", "Prepared for: Sara Demo") in items
    assert ("Heading 1", "Who they are") in items
    assert ("Normal", "Food and beverage company.") in items
    assert ("List Bullet", "Wants more reach in Egypt") in items
    assert ("Heading 1", "Sources") in items
    assert ("List Number", "Nile site") in items


def test_sections_keep_their_order(tmp_path):
    headings = [t for s, t in styles_and_text(reopen(tmp_path, make_spec())) if s == "Heading 1"]
    assert headings == ["Who they are", "Next steps", "Sources"]


def test_sources_are_clickable_links(tmp_path):
    document = reopen(tmp_path, make_spec())
    targets = [rel.target_ref for rel in document.part.rels.values() if rel.is_external]
    assert targets == ["https://nile.example/news"]
    assert document.element.xpath("//w:hyperlink")


def test_no_sources_means_no_sources_heading(tmp_path):
    document = reopen(tmp_path, make_spec(sources=[]))
    assert "Sources" not in [t for _, t in styles_and_text(document)]


def test_footer_and_properties(tmp_path):
    document = reopen(tmp_path, make_spec())
    assert document.sections[0].footer.paragraphs[0].text == FOOTER_NOTE
    assert document.core_properties.title == "Nile Foods brief"
    assert document.core_properties.author == "Integrity Agentic Media Buyer"


def test_arabic_text_is_right_to_left(tmp_path):
    spec = make_spec(
        title="تقرير العميل",
        sections=[ReportSection(heading="نظرة عامة", paragraphs=["شركة أغذية"], bullets=["نقطة"])],
    )
    document = reopen(tmp_path, spec)
    for paragraph in document.paragraphs:
        if paragraph.text in {"تقرير العميل", "نظرة عامة", "شركة أغذية", "نقطة"}:
            ppr = paragraph._p.pPr
            assert ppr is not None and ppr.find(qn("w:bidi")) is not None, paragraph.text
            rpr = paragraph.runs[0]._r.rPr
            assert rpr is not None and rpr.find(qn("w:rtl")) is not None


def test_english_text_is_left_to_right(tmp_path):
    document = reopen(tmp_path, make_spec())
    assert all(p._p.pPr is None or p._p.pPr.find(qn("w:bidi")) is None for p in document.paragraphs)


def test_control_characters_do_not_break_the_file(tmp_path):
    spec = make_spec(
        sections=[ReportSection(heading="Bad\x00 heading", paragraphs=["text\x0bwith\x1fcontrols"])]
    )
    items = styles_and_text(reopen(tmp_path, spec))
    assert ("Heading 1", "Bad heading") in items
    assert ("Normal", "textwithcontrols") in items


def test_empty_paragraphs_and_bullets_are_skipped(tmp_path):
    spec = make_spec(sections=[ReportSection(heading="H", paragraphs=["  "], bullets=["", "ok"])])
    items = styles_and_text(reopen(tmp_path, spec))
    assert ("List Bullet", "ok") in items
    assert sum(1 for s, _ in items if s == "List Bullet") == 1


def test_markup_in_text_stays_plain_text(tmp_path):
    text = "<script>alert(1)</script> & =cmd|' /C calc'!A0"
    document = reopen(tmp_path, make_spec(sections=[ReportSection(heading="H", paragraphs=[text])]))
    assert ("Normal", text) in styles_and_text(document)


def test_a_company_template_is_used_when_it_exists(tmp_path):
    template = tmp_path / "client_brief.docx"
    base = Document()
    base.add_paragraph("COMPANY LETTERHEAD")
    base.save(str(template))

    texts = [t for _, t in styles_and_text(reopen(tmp_path, make_spec(), template))]
    assert texts[0] == "COMPANY LETTERHEAD"
    assert "Nile Foods brief" in texts


def test_a_missing_template_falls_back_to_the_default(tmp_path):
    document = build_document(make_spec(), tmp_path / "nope.docx")
    assert document.paragraphs[0].text == "Nile Foods brief"


def test_clean_trims_and_removes_controls():
    assert clean("  a\x00b \n") == "ab"
