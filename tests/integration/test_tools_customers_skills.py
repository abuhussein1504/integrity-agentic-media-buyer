import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.db.models import AuditLog
from app.db.repositories import research as research_repo
from app.tools.customers import NOT_FOUND, find_customer, get_customer
from app.tools.recent_findings import recent_findings
from app.tools.skills import load_skill
from tests.factories import (
    add_contact,
    add_interaction,
    make_ctx,
    make_customer,
    make_tenant,
    make_user,
)


async def audit_rows(session, action):
    await session.flush()
    rows = (await session.execute(select(AuditLog).where(AuditLog.action == action))).scalars()
    return list(rows)


# ---- find_customer ----------------------------------------------------------------------------


async def test_find_customer_returns_short_cards_and_logs(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", "C002", assigned_to=[sara])

    cards = await find_customer(make_ctx(session, sara), "nile")
    assert cards == [
        {
            "id": str(customer.id),
            "client_id": "C002",
            "name": "Nile Foods",
            "industry": "Retail",
            "status": "active",
        }
    ]
    row = (await audit_rows(session, "tool.find_customer"))[0]
    assert row.details == {"query": "nile", "count": 1}


async def test_find_customer_shows_nothing_for_other_peoples_clients(session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", assigned_to=[omar])
    assert await find_customer(make_ctx(session, sara), "") == []


# ---- get_customer -----------------------------------------------------------------------------


async def test_get_customer_returns_details_contacts_and_interactions(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(
        session, tenant, "Nile Foods", web_links={"website": "https://nile.example"},
        assigned_to=[sara],
    )
    await add_contact(session, customer, "Amr")
    await add_interaction(session, customer, "Talked budget", datetime(2026, 11, 3, tzinfo=UTC))

    result = await get_customer(make_ctx(session, sara), str(customer.id))
    assert result["name"] == "Nile Foods"
    assert result["web_links"] == {"website": "https://nile.example"}
    assert result["contacts"][0]["name"] == "Amr"
    assert result["recent_interactions"] == [
        {"date": "2026-11-03", "kind": "call", "summary": "Talked budget"}
    ]
    row = (await audit_rows(session, "tool.get_customer"))[0]
    assert (row.target_type, row.target_id) == ("customer", str(customer.id))
    assert row.details == {"allowed": True}


async def test_get_customer_without_access_looks_the_same_as_not_found(session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[omar])

    denied = await get_customer(make_ctx(session, sara), str(customer.id))
    missing = await get_customer(make_ctx(session, sara), str(uuid.uuid4()))
    assert denied == missing == {"error": NOT_FOUND}
    assert (await audit_rows(session, "tool.get_customer"))[0].details == {"allowed": False}


async def test_get_customer_with_a_bad_id_is_not_found(session):
    sara = await make_user(session, await make_tenant(session))
    assert await get_customer(make_ctx(session, sara), "not-a-uuid") == {"error": NOT_FOUND}


# ---- recent_findings --------------------------------------------------------------------------


async def seed_finding(session, user, customer, url="https://a.com/1", hours_ago=1):
    finding = await research_repo.add_finding(
        session, user, f"{customer.name}: news", "Opened a factory", url, "News", customer.id
    )
    finding.created_at = datetime.now(UTC) - timedelta(hours=hours_ago)
    await session.flush()
    return finding


async def test_recent_findings_for_all_my_clients(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    finding = await seed_finding(session, sara, customer)

    result = await recent_findings(make_ctx(session, sara))
    assert result["count"] == 1 and result["days"] == 7
    assert "internet" in result["note"]
    assert result["findings"][0] == {
        "client": "Nile Foods",
        "topic": "Nile Foods: news",
        "summary": "Opened a factory",
        "source_url": "https://a.com/1",
        "saved_on": finding.created_at.date().isoformat(),
    }
    row = (await audit_rows(session, "tool.recent_findings"))[0]
    assert row.target_id is None and row.details == {"days": 7, "results": 1}


async def test_recent_findings_for_one_client_sets_the_audit_target(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    nile = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    cairo = await make_customer(session, tenant, "Cairo Fitness", assigned_to=[sara])
    await seed_finding(session, sara, nile, "https://a.com/1")
    await seed_finding(session, sara, cairo, "https://a.com/2")

    result = await recent_findings(make_ctx(session, sara), client="Cairo Fitness")
    assert [f["client"] for f in result["findings"]] == ["Cairo Fitness"]
    row = (await audit_rows(session, "tool.recent_findings"))[0]
    assert (row.target_type, row.target_id) == ("customer", str(cairo.id))


async def test_recent_findings_clamps_days(session):
    sara = await make_user(session, await make_tenant(session))
    assert (await recent_findings(make_ctx(session, sara), days=0))["days"] == 1
    assert (await recent_findings(make_ctx(session, sara), days=5000))["days"] == 90


async def test_recent_findings_unknown_or_forbidden_client(session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", assigned_to=[omar])
    assert await recent_findings(make_ctx(session, sara), client="Nile") == {"error": NOT_FOUND}
    assert await recent_findings(make_ctx(session, sara), client="Nope") == {"error": NOT_FOUND}


async def test_recent_findings_asks_when_several_clients_match(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", "C001", assigned_to=[sara])
    await make_customer(session, tenant, "Nile Bank", "C002", assigned_to=[sara])

    result = await recent_findings(make_ctx(session, sara), client="Nile")
    assert "Several clients match" in result["error"]
    assert {m["client_id"] for m in result["matches"]} == {"C001", "C002"}


async def test_recent_findings_exact_name_wins_over_partial_matches(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile", "C001", assigned_to=[sara])
    await make_customer(session, tenant, "Nile Bank", "C002", assigned_to=[sara])
    result = await recent_findings(make_ctx(session, sara), client="nile")
    assert "error" not in result


async def test_blank_client_means_all_clients(session):
    sara = await make_user(session, await make_tenant(session))
    assert (await recent_findings(make_ctx(session, sara), client="  "))["count"] == 0


# ---- load_skill -------------------------------------------------------------------------------


async def test_load_skill_returns_the_steps_and_logs(session):
    sara = await make_user(session, await make_tenant(session))
    result = await load_skill(make_ctx(session, sara), " Market-Research ")
    assert result["skill"] == "market-research"
    assert "research_client" in result["steps"]
    assert (await audit_rows(session, "tool.load_skill"))[0].details == {"skill": "market-research"}


async def test_load_skill_refuses_skills_outside_the_role(session):
    sara = await make_user(session, await make_tenant(session))
    ctx = make_ctx(session, sara)
    ctx.deps.role = ctx.deps.role.model_copy(update={"skills": ["client-brief"]})

    result = await load_skill(ctx, "market-research")
    assert result == {"error": "That skill is not available to you.", "available": ["client-brief"]}
    assert await audit_rows(session, "tool.load_skill") == []


async def test_load_skill_cannot_read_arbitrary_files(session):
    sara = await make_user(session, await make_tenant(session))
    result = await load_skill(make_ctx(session, sara), "../personas/base/SOUL")
    assert "error" in result


async def test_load_skill_reports_a_broken_skill_file(session):
    sara = await make_user(session, await make_tenant(session))
    ctx = make_ctx(session, sara)
    ctx.deps.role = ctx.deps.role.model_copy(update={"skills": ["ghost-skill"]})
    assert await load_skill(ctx, "ghost-skill") == {"error": "That skill could not be loaded."}
