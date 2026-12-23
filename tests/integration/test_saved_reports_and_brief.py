from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from docx import Document
from sqlalchemy import select

from app.agent import core, runner
from app.db.models import AuditLog, ClientProfile, File, SavedReport, Tenant
from app.db.repositories import profiles as profiles_repo
from app.db.repositories import research as research_repo
from app.db.repositories import saved_reports as saved_repo
from app.documents.from_text import headings_of
from app.security.rate_limit import report_limiter, web_limiter
from app.tools import client_brief as brief_tool
from app.tools import research_client as rc
from app.tools.client_brief import client_brief, format_brief_entry
from app.tools.report_to_word import convert_text, report_to_word
from app.tools.resolve import NOT_FOUND
from tests.factories import (
    add_contact,
    add_interaction,
    make_ctx,
    make_customer,
    make_tenant,
    make_user,
)
from tests.helpers import scripted_model, text_reply, tool_call
from tests.integration.test_research_flow import LINKS, FakeWeb

REPORT = (
    "Nile Foods:\n• Opened a factory. https://nile.example/news\n\n"
    "Delta Motors:\n• New model. https://delta.example/a\n\nOnly updates you have not seen before."
)


async def clients(session, names=("Nile Foods", "Delta Motors"), links=None):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant, name="Sara Demo")
    customers = [
        await make_customer(session, tenant, n, web_links=links or {}, assigned_to=[sara])
        for n in names
    ]
    return tenant, sara, customers


def docx_text(file: File | Path) -> str:
    path = file if isinstance(file, Path) else Path(file.storage_path)
    return "\n".join(p.text for p in Document(str(path)).paragraphs)


# ---- the saved-report table --------------------------------------------------------------


async def test_the_latest_report_can_be_found_by_kind_and_client(session):
    _, sara, _ = await clients(session)
    await saved_repo.save_report(session, sara, "report", "R1", "Nile Foods:\n• a", ["Nile Foods"])
    await saved_repo.save_report(
        session, sara, "brief", "B1", "Delta Motors:\n• b", ["Delta Motors"]
    )
    await saved_repo.save_report(
        session, sara, "report", "R2", REPORT, ["Nile Foods", "Delta Motors"]
    )

    assert (await saved_repo.latest_report(session, sara)).title == "R2"  # type: ignore[union-attr]
    assert (await saved_repo.latest_report(session, sara, "brief")).title == "B1"  # type: ignore[union-attr]
    assert (await saved_repo.latest_report(session, sara, client="delta motors")).title == "R2"  # type: ignore[union-attr]
    assert (await saved_repo.latest_report(session, sara, "report", "Nile Foods")).title == "R2"  # type: ignore[union-attr]
    assert await saved_repo.latest_report(session, sara, "brief", "Nile Foods") is None
    assert await saved_repo.latest_report(session, sara, client="Ghost") is None


async def test_nobody_sees_another_users_saved_reports(session):
    tenant, sara, _ = await clients(session)
    other = await make_user(session, tenant)
    await saved_repo.save_report(session, sara, "report", "Mine", REPORT, ["Nile Foods"])
    assert await saved_repo.latest_report(session, other) is None
    outsider = await make_user(session, await make_tenant(session))
    assert await saved_repo.latest_report(session, outsider) is None


async def test_only_the_newest_thirty_reports_are_kept(session, monkeypatch):
    _, sara, _ = await clients(session)
    monkeypatch.setattr(saved_repo, "KEEP_PER_USER", 3)
    for n in range(5):
        await saved_repo.save_report(session, sara, "report", f"R{n}", REPORT, ["Nile Foods"])
        await session.flush()
    titles = [r.title for r in (await session.execute(select(SavedReport))).scalars()]
    assert len(titles) == 3 and "R4" in titles


# ---- client_brief --------------------------------------------------------------------------


async def test_brief_for_all_clients_when_no_name_is_given(session):
    _, sara, _ = await clients(session)
    result = await client_brief(make_ctx(session, sara))
    assert result["clients"] == ["Delta Motors", "Nile Foods"]
    text = result["text"]
    assert text.startswith("Delta Motors:\n") and "\n\nNile Foods:\n" in text
    assert "answer the user with the text field exactly" in result["note"].lower()
    assert headings_of(text) == ["Delta Motors", "Nile Foods"]


async def test_brief_for_named_clients_only(session):
    _, sara, _ = await clients(session, ("Nile Foods", "Delta Motors", "Red Sea"))
    result = await client_brief(make_ctx(session, sara), clients=["Red Sea", "nile foods"])
    assert result["clients"] == ["Nile Foods", "Red Sea"]
    assert "Delta" not in result["text"]


async def test_brief_is_saved_for_the_word_file_and_audited(session):
    _, sara, _ = await clients(session, ("Nile Foods",))
    result = await client_brief(make_ctx(session, sara), clients=["Nile Foods"])
    saved = await saved_repo.latest_report(session, sara, "brief", "Nile Foods")
    assert saved is not None and saved.text == result["text"]
    assert saved.title == "Client brief: Nile Foods" and saved.client_names == ["Nile Foods"]
    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "tool.client_brief"))
    ).scalar_one()
    assert audit.details == {"clients": 1, "named": True}
    several = await client_brief(make_ctx(session, sara))
    assert several["clients"] == ["Nile Foods"]
    await make_customer(
        session, (await session.get(Tenant, sara.tenant_id)), "Delta", assigned_to=[sara]
    )
    await client_brief(make_ctx(session, sara))
    assert (await saved_repo.latest_report(session, sara)).title == "Client brief"  # type: ignore[union-attr]


async def test_brief_shows_details_contacts_interactions_and_says_what_is_missing(session):
    tenant, sara, [nile, plain] = await clients(session, ("Nile Foods", "Plain Co"))
    nile.web_links = LINKS
    plain.industry = None
    await add_contact(session, nile, "Mona Fathy")
    await add_interaction(
        session, nile, "Asked about a second city.", datetime(2026, 11, 24, tzinfo=UTC)
    )
    text = (await client_brief(make_ctx(session, sara)))["text"]
    nile_block = text.split("\n\n")[0]
    assert "• Industry: Retail · Status: active" in nile_block
    assert "• Notes: Some notes" in nile_block
    assert "• Contact: Mona Fathy, Owner (a@b.c)" in nile_block
    assert "• 2026-11-24 call: Asked about a second city." in nile_block
    assert brief_tool.NO_RESEARCH in nile_block  # it has links but was never researched
    plain_block = text.split("\n\n")[1]
    assert "• Industry: not recorded" in plain_block
    assert "• Recent contact: none recorded" in plain_block
    assert brief_tool.NO_LINKS in plain_block
    assert tenant.id


async def test_brief_uses_the_profile_and_saved_updates(session, monkeypatch):
    _, sara, [nile] = await clients(session, ("Nile Foods",), links=LINKS)
    FakeWeb(monkeypatch)
    await rc.research_customer(make_ctx(session, sara).deps, nile)
    text = (await client_brief(make_ctx(session, sara)))["text"]
    assert "• About (from their website): Nile Foods. We opened a new factory in Giza." in text
    assert f"• Public info last researched: {datetime.now(UTC).date().isoformat()}" in text
    assert "• Public update: Nile Foods (" in text and "https://nile.example/" in text
    assert brief_tool.NO_RESEARCH not in text


async def test_a_researched_client_without_saved_updates_says_so(session):
    _, sara, [nile] = await clients(session, ("Nile Foods",), links=LINKS)
    await profiles_repo.upsert_profile(session, sara, nile.id, None, [])
    text = (await client_brief(make_ctx(session, sara)))["text"]
    assert "• Public updates: none saved in the last 90 days" in text
    assert "About (from" not in text


async def test_brief_errors(session):
    _, sara, _ = await clients(session, ("Nile Foods",))
    ctx = make_ctx(session, sara)
    assert await client_brief(ctx, clients=["Ghost"]) == {"error": NOT_FOUND}
    too_many = [f"C{n}" for n in range(11)]
    assert "at most 10" in (await client_brief(ctx, clients=too_many))["error"]
    nobody = await make_user(session, await make_tenant(session))
    assert "no clients" in (await client_brief(make_ctx(session, nobody)))["error"]


async def test_a_brief_for_everybody_stops_at_twenty_clients(session):
    _, sara, _ = await clients(session, tuple(f"Client {n:02d}" for n in range(22)))
    result = await client_brief(make_ctx(session, sara))
    assert len(result["clients"]) == 20 and "first 20" in result["left_out"]


async def test_the_brief_never_includes_clients_the_user_cannot_see(session):
    tenant, sara, _ = await clients(session, ("Mine",))
    await make_customer(session, tenant, "Secret Co", assigned_to=[])
    result = await client_brief(make_ctx(session, sara))
    assert result["clients"] == ["Mine"] and "Secret" not in result["text"]


async def test_a_client_that_loses_access_midway_is_left_out(session, monkeypatch):
    _, sara, _ = await clients(session, ("Nile Foods",))
    real = brief_tool.customers_repo.get_customer_details

    async def gone(*args, **kwargs):
        return None

    monkeypatch.setattr(brief_tool.customers_repo, "get_customer_details", gone)
    result = await client_brief(make_ctx(session, sara))
    assert result["text"] == ""
    assert real


def test_format_brief_handles_a_contact_without_details():
    from types import SimpleNamespace

    customer = SimpleNamespace(
        name="X", industry="Food", status="active", notes=None, web_links={"website": "w"}
    )
    contact = SimpleNamespace(full_name="Ann", job_title=None, email=None, phone=None)
    text = format_brief_entry(customer, [contact], [], None, [])  # type: ignore[arg-type]
    assert "• Contact: Ann\n" in text + "\n"


# ---- client profile written by research ----------------------------------------------------


async def test_research_saves_the_profile_and_a_later_empty_run_keeps_it(session, monkeypatch):
    _, sara, [nile] = await clients(session, ("Nile Foods",), links=LINKS)
    web = FakeWeb(monkeypatch)
    deps = make_ctx(session, sara).deps
    await rc.research_customer(deps, nile)
    profile = (await session.execute(select(ClientProfile))).scalar_one()
    assert profile.customer_id == nile.id and profile.tenant_id == sara.tenant_id
    assert profile.about and profile.about.startswith("Nile Foods. We opened")
    assert profile.sources[0]["url"] == "https://nile.example/"
    first_time = profile.researched_at

    web.page_error = rc.FetchError("down")  # now nothing can be read
    profile.researched_at = datetime.now(UTC) - timedelta(days=3)
    await session.flush()
    await rc.research_customer(deps, nile)
    again = (await profiles_repo.get_profiles(session, sara, [nile.id]))[nile.id]
    assert again.about and again.about.startswith("Nile Foods. We opened")  # kept
    assert again.researched_at > first_time - timedelta(days=1)
    assert len((await session.execute(select(ClientProfile))).scalars().all()) == 1


async def test_no_profile_for_a_client_without_links(session, monkeypatch):
    _, sara, [plain] = await clients(session, ("Plain Co",))
    FakeWeb(monkeypatch)
    result = await rc.research_customer(make_ctx(session, sara).deps, plain)
    assert "No website or social page is saved" in result["problems"][0]
    assert (await session.execute(select(ClientProfile))).first() is None


def test_about_text_is_short_and_starts_with_the_title():
    long_page = {"kind": "client_website_page", "title": "Acme", "_excerpt": "word " * 200}
    about = rc._about([{"kind": "x"}, long_page])  # type: ignore[list-item]
    assert about is not None and about.startswith("Acme. word word") and about.endswith("...")
    assert len(about) < 320
    same = {"kind": "client_website_page", "title": "Acme", "_excerpt": "Acme sells things."}
    assert rc._about([same]) == "Acme sells things."  # type: ignore[list-item]
    assert rc._about([{"kind": "client_site_search", "title": "t", "_excerpt": "x"}]) is None
    assert rc._about([{"kind": "client_website_page", "title": "", "_excerpt": ""}]) is None
    assert rc._about([]) is None


async def test_profiles_of_other_companies_are_never_returned(session):
    tenant, sara, [nile] = await clients(session, ("Nile Foods",))
    await profiles_repo.upsert_profile(session, sara, nile.id, "About", [])
    outsider = await make_user(session, await make_tenant(session))
    assert await profiles_repo.get_profiles(session, outsider, [nile.id]) == {}
    assert await profiles_repo.get_profiles(session, sara, []) == {}
    assert tenant.id


# ---- report_to_word --------------------------------------------------------------------------


async def test_the_last_report_becomes_a_word_file_with_every_client(session):
    _, sara, _ = await clients(session)
    await saved_repo.save_report(
        session, sara, "report", "Client report", REPORT, ["Nile Foods", "Delta Motors"]
    )
    ctx = make_ctx(session, sara)
    result = await report_to_word(ctx)
    assert (
        result["created"] is True
        and result["covers"] == ["Delta Motors", "Nile Foods"]
        or (sorted(result["covers"]) == ["Delta Motors", "Nile Foods"])
    )
    assert result["filename"].startswith("client-report_2-clients_")
    record = (await session.execute(select(File))).scalar_one()
    assert record.kind == "client_report" and record.customer_id is None
    body = docx_text(record)
    assert "Nile Foods" in body and "Delta Motors" in body
    assert "Opened a factory. https://nile.example/news" in body
    assert ctx.deps.outbox[0].filename == record.filename
    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "tool.build_report"))
    ).scalar_one()
    assert audit.details["from_saved_report"] and audit.details["clients"]


async def test_one_clients_part_of_a_saved_brief_in_word(session):
    _, sara, _ = await clients(session)
    await client_brief(make_ctx(session, sara))  # saved, both clients
    ctx = make_ctx(session, sara)
    result = await report_to_word(ctx, which="brief", client="delta motors")
    assert result["created"] and result["covers"] == ["Delta Motors"]
    record = (await session.execute(select(File))).scalar_one()
    assert (
        record.kind == "client_brief"
        and "Delta Motors" in record.filename.replace("-", " ").title()
    )
    body = docx_text(record)
    assert "Delta Motors" in body and "Nile Foods" not in body
    assert "Industry" in body


async def test_which_picks_between_a_report_and_a_brief(session):
    _, sara, _ = await clients(session)
    await saved_repo.save_report(
        session, sara, "report", "Client report", REPORT, ["Nile Foods", "Delta Motors"]
    )
    await client_brief(make_ctx(session, sara), clients=["Nile Foods"])  # newer, a brief
    ctx = make_ctx(session, sara)
    assert (await report_to_word(ctx, which="report"))["filename"].startswith("client-report")
    assert (await report_to_word(ctx, which="brief"))["filename"].startswith("client-brief")
    assert (await report_to_word(ctx))["filename"].startswith("client-brief")  # the last one


async def test_nothing_saved_gives_a_clear_error(session):
    _, sara, _ = await clients(session)
    ctx = make_ctx(session, sara)
    assert "no saved report or brief" in (await report_to_word(ctx))["error"].lower()
    assert (
        "no saved brief for Nile Foods"
        in (await report_to_word(ctx, which="brief", client="Nile Foods"))["error"]
    )
    assert not ctx.deps.outbox


async def test_a_run_that_cannot_make_files_says_so(session):
    _, sara, _ = await clients(session)
    ctx = make_ctx(session, sara, allow_files=False)
    assert "Files cannot be made" in (await report_to_word(ctx))["error"]
    deps_result = await convert_text(ctx.deps, "report", "T", REPORT)
    assert "Files cannot be made" in deps_result["error"]


async def test_just_written_text_is_saved_and_converted(session):
    _, sara, _ = await clients(session)
    ctx = make_ctx(session, sara)
    result = await report_to_word(ctx, which="brief", text="Nile Foods:\n• Industry: Retail")
    assert result["created"] and result["filename"].startswith("client-brief_nile-foods")
    saved = await saved_repo.latest_report(session, sara)
    assert saved is not None and saved.kind == "brief" and saved.client_names == ["Nile Foods"]
    again = await report_to_word(make_ctx(session, sara), text="Delta Motors:\n• x")
    assert again["filename"].startswith("client-report_delta-motors")


async def test_text_that_is_not_about_clients_is_not_converted(session):
    _, sara, _ = await clients(session)
    ctx = make_ctx(session, sara)
    plain = await convert_text(ctx.deps, "report", "T", "Nothing new since your last report.")
    assert "not a report about clients" in plain["error"]
    assert (
        "not a report about clients"
        in (await convert_text(ctx.deps, "report", "T", REPORT, only_client="Ghost"))["error"]
    )
    assert "nothing to put" not in plain["error"]


async def test_clients_the_user_lost_access_to_are_left_out_of_the_file(session):
    tenant, sara, [nile, delta] = await clients(session)
    text = REPORT
    from sqlalchemy import delete

    from app.db.models import CustomerAccess

    await session.execute(delete(CustomerAccess).where(CustomerAccess.customer_id == delta.id))
    ctx = make_ctx(session, sara)
    result = await convert_text(ctx.deps, "report", "Client report", text)
    assert result["created"] and result["covers"] == ["Nile Foods"]
    assert result["left_out"] == ["Delta Motors"]
    record = (await session.execute(select(File))).scalar_one()
    assert record.customer_id == nile.id and "Delta Motors" not in docx_text(record)

    await session.execute(delete(CustomerAccess).where(CustomerAccess.customer_id == nile.id))
    nothing = await convert_text(make_ctx(session, sara).deps, "report", "T", text)
    assert "No client in that report is available" in nothing["error"]
    assert tenant.id


async def test_a_too_long_report_is_refused(session, monkeypatch):
    from app.tools import report_to_word as module

    _, sara, _ = await clients(session)
    monkeypatch.setattr(module, "MAX_CHARS", 50)
    result = await convert_text(make_ctx(session, sara).deps, "report", "T", REPORT)
    assert "too long" in result["error"]


async def test_the_hourly_file_limit_still_applies(session, monkeypatch):
    _, sara, _ = await clients(session)
    monkeypatch.setattr(report_limiter, "allow", lambda key: False)
    result = await convert_text(make_ctx(session, sara).deps, "report", "T", REPORT)
    assert "hourly report limit" in result["error"]


async def test_the_text_of_the_word_file_is_the_saved_text_not_a_rewrite(session):
    _, sara, _ = await clients(session, ("Nile Foods",))
    original = (
        "Nile Foods:\n• Quote: 'exact words', figures 12.5% and 3,400 units. https://n.example/a"
    )
    await saved_repo.save_report(session, sara, "report", "Client report", original, ["Nile Foods"])
    await report_to_word(make_ctx(session, sara))
    record = (await session.execute(select(File))).scalar_one()
    assert "Quote: 'exact words', figures 12.5% and 3,400 units. https://n.example/a" in docx_text(
        record
    )


# ---- reports shown in chat are saved by the agent run -----------------------------------------


async def _no_preferences(text, allowed, current):
    return [], 0, 0


def use_chat_model(monkeypatch, *responses):
    core.build_agent.cache_clear()
    monkeypatch.setattr(core, "build_model", lambda: scripted_model(*responses))
    monkeypatch.setattr(runner, "extract_preferences", _no_preferences)


async def test_a_report_shown_in_chat_is_saved_exactly_as_the_user_saw_it(session, monkeypatch):
    _, sara, [nile, _delta] = await clients(session)
    await research_repo.add_finding(
        session,
        sara,
        topic="Nile: News",
        summary="x",
        source_url="https://nile.example/news",
        source_title="News",
        customer_id=nile.id,
    )
    shown = "Nile Foods:\n• Opened a factory. https://nile.example/news\n\nOnly updates you have not seen before."
    use_chat_model(
        monkeypatch,
        tool_call("recent_findings", days=7, only_new=True),
        text_reply(shown),
    )
    assert await runner.handle_message(session, sara, "give me a report") == shown
    saved = await saved_repo.latest_report(session, sara, "report")
    assert saved is not None and saved.text == shown and saved.client_names == ["Nile Foods"]

    use_chat_model(monkeypatch, tool_call("report_to_word", which="report"), text_reply("Done."))
    files: list = []
    await runner.handle_message(session, sara, "convert to word", outbox=files)
    assert len(files) == 1 and "Nile Foods" in docx_text(files[0].path)


async def test_an_answer_with_nothing_new_is_not_saved_as_a_report(session, monkeypatch):
    _, sara, _ = await clients(session)
    use_chat_model(
        monkeypatch,
        tool_call("recent_findings", days=7, only_new=True),
        text_reply("Nothing new since your last report."),
    )
    await runner.handle_message(session, sara, "give me a report")
    assert await saved_repo.latest_report(session, sara) is None


async def test_an_answer_without_client_headings_is_not_saved(session, monkeypatch):
    _, sara, [nile, _] = await clients(session)
    await research_repo.add_finding(
        session,
        sara,
        topic="t",
        summary="s",
        source_url="https://nile.example/n",
        source_title="n",
        customer_id=nile.id,
    )
    use_chat_model(
        monkeypatch,
        tool_call("recent_findings", days=7, only_new=True),
        text_reply("There is one update about Nile Foods."),
    )
    await runner.handle_message(session, sara, "what is new?")
    assert await saved_repo.latest_report(session, sara) is None
    assert web_limiter  # imported for the other tests
