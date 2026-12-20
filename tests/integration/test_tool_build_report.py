import uuid
from pathlib import Path

import pytest
from docx import Document
from sqlalchemy import select

from app.db.models import AuditLog, File
from app.documents.word import ReportSection, ReportSource
from app.security.rate_limit import report_limiter
from app.security.url_safety import normalize_url
from app.tools import reports
from app.tools.reports import build_report
from app.tools.resolve import NOT_FOUND
from tests.factories import make_ctx, make_customer, make_tenant, make_user

SECTIONS = [ReportSection(heading="Overview", paragraphs=["Text"], bullets=["One", "Two"])]


async def setup(session, name="Nile Foods"):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant, name="Sara Demo")
    customer = await make_customer(session, tenant, name, assigned_to=[sara])
    return sara, customer, make_ctx(session, sara)


async def test_report_is_built_saved_recorded_and_queued(session):
    sara, customer, ctx = await setup(session)
    ctx.deps.seen_urls.add(normalize_url("https://nile.example/news"))
    sources = [ReportSource(title="News", url="https://nile.example/news/")]

    result = await build_report(ctx, "brief", ["Nile Foods"], "Nile brief", SECTIONS, sources)

    assert result["created"] is True
    assert result["filename"].startswith("client-brief_nile-foods_")
    assert "sent to the user automatically" in result["note"]

    record = (await session.execute(select(File))).scalar_one()
    assert str(record.id) == result["file_id"]
    assert (record.kind, record.customer_id) == ("client_brief", customer.id)
    assert (record.owner_user_id, record.tenant_id) == (sara.id, sara.tenant_id)
    assert record.filename == result["filename"]
    path = Path(record.storage_path)
    assert path.is_file() and record.size_bytes == path.stat().st_size
    assert path.name == f"{record.id}.docx"
    assert Document(str(path)).paragraphs[0].text == "Nile brief"

    [queued] = ctx.deps.outbox
    assert (queued.path, queued.filename, queued.caption) == (path, record.filename, "Nile brief")

    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "tool.build_report"))
    ).scalar_one()
    assert (audit.user_id, audit.target_type, audit.target_id) == (
        sara.id,
        "customer",
        str(customer.id),
    )
    assert audit.details == {
        "file_id": str(record.id),
        "kind": "client_brief",
        "sections": 1,
        "sources": 1,
    }


async def test_research_report_kind(session):
    _, _, ctx = await setup(session)
    result = await build_report(ctx, "research_report", ["Nile Foods"], "Research", SECTIONS)
    assert result["filename"].startswith("research-report_")
    assert (await session.execute(select(File))).scalar_one().kind == "research_report"


async def test_sources_saved_earlier_for_the_client_are_accepted(session):
    from app.db.repositories import research as research_repo

    sara, customer, ctx = await setup(session)
    await research_repo.add_finding(
        session, sara, "T", "S", "https://nile.example/old", None, customer.id
    )
    sources = [ReportSource(title="Old", url="https://nile.example/old")]
    assert (await build_report(ctx, "brief", ["Nile Foods"], "T", SECTIONS, sources))["created"]


async def test_invented_sources_are_refused_and_nothing_is_created(session):
    _, _, ctx = await setup(session)
    sources = [ReportSource(title="Fake", url="https://invented.example/x")]
    result = await build_report(ctx, "brief", ["Nile Foods"], "T", SECTIONS, sources)
    assert result["sources_not_found"] == ["https://invented.example/x"]
    assert (await session.execute(select(File))).first() is None
    assert ctx.deps.outbox == []


async def test_a_source_saved_for_another_client_is_not_accepted(session):
    from app.db.repositories import research as research_repo

    sara, customer, ctx = await setup(session)
    other = await make_customer(session, await _tenant_of(session, customer), "Other", assigned_to=[sara])
    await research_repo.add_finding(session, sara, "T", "S", "https://other.example/a", None, other.id)
    sources = [ReportSource(title="Other", url="https://other.example/a")]
    result = await build_report(ctx, "brief", ["Nile Foods"], "T", SECTIONS, sources)
    assert "sources_not_found" in result


async def _tenant_of(session, customer):
    from app.db.models import Tenant

    tenant = await session.get(Tenant, customer.tenant_id)
    assert tenant is not None
    return tenant


async def test_client_without_access_looks_like_a_missing_client(session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    await make_customer(session, tenant, "Secret Client", assigned_to=[omar])
    ctx = make_ctx(session, sara)
    assert await build_report(ctx, "brief", ["Secret Client"], "T", SECTIONS) == {"error": NOT_FOUND}
    assert (await session.execute(select(File))).first() is None


async def test_several_matching_clients_ask_the_user(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", "C001", assigned_to=[sara])
    await make_customer(session, tenant, "Nile Bank", "C002", assigned_to=[sara])
    result = await build_report(make_ctx(session, sara), "brief", ["Nile"], "T", SECTIONS)
    assert "Several clients match" in result["error"]


async def test_blank_client_name(session):
    _, _, ctx = await setup(session)
    assert await build_report(ctx, "brief", ["  "], "T", SECTIONS) == {
        "error": "Name between 1 and 10 clients."
    }
    assert "error" in await build_report(ctx, "brief", [], "T", SECTIONS)


@pytest.mark.parametrize(
    ("title", "sections", "message"),
    [
        ("  ", SECTIONS, "needs a title"),
        ("T", [], "between 1 and 12 sections"),
        ("T", SECTIONS * 13, "between 1 and 12 sections"),
        ("T", [ReportSection(heading="H", paragraphs=["x" * 1000] * 10)] * 3, "too long"),
    ],
)
async def test_bad_content_is_refused(session, title, sections, message):
    _, _, ctx = await setup(session)
    result = await build_report(ctx, "brief", ["Nile Foods"], title, sections)
    assert message in result["error"]
    assert (await session.execute(select(File))).first() is None


async def test_too_many_sources(session):
    _, _, ctx = await setup(session)
    sources = [ReportSource(title="s", url=f"https://a.com/{i}") for i in range(21)]
    result = await build_report(ctx, "brief", ["Nile Foods"], "T", SECTIONS, sources)
    assert result == {"error": "Use at most 20 sources."}


async def test_long_titles_are_cut(session):
    _, _, ctx = await setup(session)
    await build_report(ctx, "brief", ["Nile Foods"], "x" * 400, SECTIONS)
    assert len(ctx.deps.outbox[0].caption) == 150


async def test_hourly_report_limit(session):
    sara, _, ctx = await setup(session)
    while report_limiter.allow(str(sara.id)):
        pass
    assert await build_report(ctx, "brief", ["Nile Foods"], "T", SECTIONS) == {
        "error": reports.REPORT_LIMIT
    }
    assert (await session.execute(select(File))).first() is None


async def test_disk_errors_leave_no_record(session, monkeypatch):
    _, _, ctx = await setup(session)

    def broken(spec, path, template):
        path.write_bytes(b"half")
        raise OSError("disk full")

    monkeypatch.setattr(reports, "write_report", broken)
    result = await build_report(ctx, "brief", ["Nile Foods"], "T", SECTIONS)
    assert result == {"error": "I could not create the file right now."}
    assert (await session.execute(select(File))).first() is None
    assert ctx.deps.outbox == []


async def test_text_from_the_model_cannot_change_where_the_file_is_stored(session):
    sara, _, ctx = await setup(session, name="../../etc/passwd")
    result = await build_report(ctx, "brief", ["passwd"], "../../../evil", SECTIONS)
    record = (await session.execute(select(File))).scalar_one()
    path = Path(record.storage_path)
    assert path.name == f"{record.id}.docx"
    assert str(sara.tenant_id) in str(path.parent)
    assert ".." not in result["filename"] and "/" not in result["filename"]


async def test_a_company_template_is_used(session, monkeypatch, tmp_path):
    _, _, ctx = await setup(session)
    base = Document()
    base.add_paragraph("LETTERHEAD")
    base.save(str(tmp_path / "client_brief.docx"))
    monkeypatch.setattr(reports, "TEMPLATES_DIR", tmp_path)
    await build_report(ctx, "brief", ["Nile Foods"], "T", SECTIONS)
    assert Document(str(ctx.deps.outbox[0].path)).paragraphs[0].text == "LETTERHEAD"


async def test_two_reports_get_two_files(session):
    _, _, ctx = await setup(session)
    await build_report(ctx, "brief", ["Nile Foods"], "A", SECTIONS)
    await build_report(ctx, "brief", ["Nile Foods"], "B", SECTIONS)
    first, second = ctx.deps.outbox
    assert first.path != second.path and first.path.is_file() and second.path.is_file()
    assert uuid.UUID(first.path.stem) != uuid.UUID(second.path.stem)
