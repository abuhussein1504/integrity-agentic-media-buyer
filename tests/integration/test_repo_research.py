from datetime import UTC, datetime, timedelta

from app.db.repositories import research as repo
from tests.factories import make_customer, make_tenant, make_user


async def save(session, user, customer, url="https://a.com/1", topic="Topic", age_hours=0):
    finding = await repo.add_finding(session, user, topic, "Summary", url, "Title", customer.id)
    finding.created_at = datetime.now(UTC) - timedelta(hours=age_hours)
    await session.flush()
    return finding


async def test_add_finding_stores_client_user_and_company(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])

    finding = await repo.add_finding(session, sara, "T", "S", "https://a.com", None, customer.id)
    assert finding.id is not None
    assert finding.customer_id == customer.id
    assert finding.created_by_user_id == sara.id
    assert finding.tenant_id == tenant.id
    assert finding.source_title is None
    assert finding.fetched_at is not None


async def test_finding_exists_only_inside_the_time_window(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await save(session, sara, customer, "https://a.com/recent", age_hours=1)
    await save(session, sara, customer, "https://a.com/old", age_hours=30)

    assert await repo.finding_exists(session, sara, customer.id, "https://a.com/recent")
    assert not await repo.finding_exists(session, sara, customer.id, "https://a.com/old")
    assert await repo.finding_exists(session, sara, customer.id, "https://a.com/old", hours=48)
    assert not await repo.finding_exists(session, sara, customer.id, "https://a.com/other")


async def test_finding_exists_is_per_client_and_company(session):
    tenant, other = await make_tenant(session), await make_tenant(session)
    sara = await make_user(session, tenant)
    stranger = await make_user(session, other)
    first = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    second = await make_customer(session, tenant, "Cairo Fitness", assigned_to=[sara])
    await save(session, sara, first, "https://a.com/1")

    assert not await repo.finding_exists(session, sara, second.id, "https://a.com/1")
    assert not await repo.finding_exists(session, stranger, first.id, "https://a.com/1")


async def test_recent_findings_newest_first_with_client_name(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await save(session, sara, customer, "https://a.com/old", "Old", age_hours=48)
    await save(session, sara, customer, "https://a.com/new", "New", age_hours=1)

    rows = await repo.recent_findings(session, sara, days=7)
    assert [(f.topic, name) for f, name in rows] == [("New", "Nile Foods"), ("Old", "Nile Foods")]


async def test_recent_findings_respects_days_and_limit(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await save(session, sara, customer, "https://a.com/1", age_hours=1)
    await save(session, sara, customer, "https://a.com/2", age_hours=2)
    await save(session, sara, customer, "https://a.com/3", age_hours=24 * 10)

    assert len(await repo.recent_findings(session, sara, days=1)) == 2
    assert len(await repo.recent_findings(session, sara, days=30)) == 3
    assert len(await repo.recent_findings(session, sara, days=30, limit=1)) == 1


async def test_recent_findings_can_be_limited_to_one_client(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    nile = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    cairo = await make_customer(session, tenant, "Cairo Fitness", assigned_to=[sara])
    await save(session, sara, nile, "https://a.com/1")
    await save(session, sara, cairo, "https://a.com/2")

    rows = await repo.recent_findings(session, sara, customer_id=cairo.id)
    assert [name for _, name in rows] == ["Cairo Fitness"]


async def test_recent_findings_hide_clients_without_access(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    omar = await make_user(session, tenant)
    mine = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    theirs = await make_customer(session, tenant, "Cairo Fitness", assigned_to=[omar])
    await save(session, omar, mine, "https://a.com/1")
    await save(session, omar, theirs, "https://a.com/2")

    assert [n for _, n in await repo.recent_findings(session, sara)] == ["Nile Foods"]
    assert await repo.recent_findings(session, sara, customer_id=theirs.id) == []


async def test_manager_reads_findings_of_all_clients(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    manager = await make_user(session, tenant, role="general_manager")
    nile = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    cairo = await make_customer(session, tenant, "Cairo Fitness")
    await save(session, sara, nile, "https://a.com/1")
    await save(session, sara, cairo, "https://a.com/2")

    assert len(await repo.recent_findings(session, manager)) == 2


async def test_recent_findings_never_cross_companies(session):
    tenant, other = await make_tenant(session), await make_tenant(session)
    sara = await make_user(session, tenant)
    stranger = await make_user(session, other, role="admin")
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await save(session, sara, customer, "https://a.com/1")

    assert await repo.recent_findings(session, stranger) == []


async def test_findings_without_a_client_are_not_listed(session):
    tenant = await make_tenant(session)
    manager = await make_user(session, tenant, role="admin")
    await repo.add_finding(session, manager, "General", "S", "https://a.com", None, None)
    assert await repo.recent_findings(session, manager) == []
