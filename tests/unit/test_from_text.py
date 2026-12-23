from app.documents.from_text import headings_of, parse_report_text

REPORT = """Python Test Client:
• Welcome to [Python.org](https://python.org/) – Get Started. https://www.python.org

**PHP:**
- PHP 8.2.37 released. https://www.php.net
* second item
1. numbered item

Only updates you have not seen before."""


def test_each_client_line_starts_a_section_with_its_bullets():
    sections = parse_report_text(REPORT)
    assert [s.heading for s in sections] == ["Python Test Client", "PHP"]
    assert sections[0].bullets == [
        "Welcome to Python.org (https://python.org/) – Get Started. https://www.python.org"
    ]
    assert sections[1].bullets == [
        "PHP 8.2.37 released. https://www.php.net",
        "second item",
        "numbered item",
    ]
    assert sections[1].paragraphs == ["Only updates you have not seen before."]


def test_headings_are_found_in_every_style():
    text = "## Nile Foods:\n• a\n\n**Delta Motors:**\n• b\n\nRed Sea:\n\nNile Foods:\n• again"
    assert headings_of(text) == ["Nile Foods", "Delta Motors", "Red Sea"]


def test_links_and_long_lines_are_not_headings():
    assert headings_of("See https://example.com/x:\nA very " + "long " * 40 + "line:\n") == []
    assert headings_of("• Nile Foods:\n") == []


def test_text_before_the_first_heading_gets_a_default_heading():
    sections = parse_report_text("Intro line.\n\nNile:\n• x", default_heading="Brief")
    assert [s.heading for s in sections] == ["Brief", "Nile"]
    assert sections[0].paragraphs == ["Intro line."]
    assert parse_report_text("") == []
    assert parse_report_text("\n\n  \n") == []


def test_a_long_section_continues_in_another_section_with_the_same_heading():
    text = "Nile:\n" + "\n".join(f"• item {n}" for n in range(20))
    sections = parse_report_text(text)
    assert [s.heading for s in sections] == ["Nile", "Nile (continued)"]
    assert len(sections[0].bullets) == 15 and len(sections[1].bullets) == 5
    paragraphs = parse_report_text("Nile:\n" + "\n".join(f"line {n}" for n in range(12)))
    assert [len(s.paragraphs) for s in paragraphs] == [10, 2]


def test_empty_markup_lines_are_skipped():
    assert [s.bullets for s in parse_report_text("Nile:\n• **\n• real")] == [["real"]]
