import uuid
from datetime import UTC, datetime, timedelta

from app.db.repositories import customers as repo
from tests.factories import (
    add_contact,
    add_interaction,
    make_customer,
    make_tenant,
    make_user,
)


async def test_user_sees_only_assigned_clients(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    omar = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await make_customer(session, tenant, "Cairo Fitness", assigned_to=[omar])

    assert [c.name for c in await repo.find_customers(session, sara, "")] == ["Nile Foods"]
    assert [c.name for c in await repo.find_customers(session, omar, "")] == ["Cairo Fitness"]


async def test_manager_sees_every_client_of_the_company(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    manager = await make_user(session, tenant, role="general_manager")
    await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await make_customer(session, tenant, "Cairo Fitness")

    names = [c.name for c in await repo.find_customers(session, manager, "")]
    assert names == ["Cairo Fitness", "Nile Foods"]  # sorted by name


async def test_other_companies_are_never_visible(session):
    ours, theirs = await make_tenant(session), await make_tenant(session)
    manager = await make_user(session, ours, role="admin")
    outsider = await make_user(session, theirs, role="admin")
    await make_customer(session, theirs, "Nile Foods")

    assert await repo.find_customers(session, manager, "Nile") == []
    assert len(await repo.find_customers(session, outsider, "Nile")) == 1


async def test_search_by_part_of_name_is_case_insensitive(session):
    tenant = await make_tenant(session)
    manager = await make_user(session, tenant, role="admin")
    await make_customer(session, tenant, "Nile Foods Industries")
    await make_customer(session, tenant, "Cairo Fitness")

    found = await repo.find_customers(session, manager, "  FOODS ")
    assert [c.name for c in found] == ["Nile Foods Industries"]


async def test_search_by_exact_client_id(session):
    tenant = await make_tenant(session)
    manager = await make_user(session, tenant, role="admin")
    await make_customer(session, tenant, "Nile Foods", external_id="C002")
    await make_customer(session, tenant, "Cairo Fitness", external_id="C003")

    assert [c.name for c in await repo.find_customers(session, manager, "C002")] == ["Nile Foods"]
    assert await repo.find_customers(session, manager, "C00") == []  # not a prefix search


async def test_like_wildcards_in_the_query_are_taken_literally(session):
    tenant = await make_tenant(session)
    manager = await make_user(session, tenant, role="admin")
    await make_customer(session, tenant, "Nile Foods")
    await make_customer(session, tenant, "100% Juice")
    await make_customer(session, tenant, "Under_Score")

    assert [c.name for c in await repo.find_customers(session, manager, "%")] == ["100% Juice"]
    assert [c.name for c in await repo.find_customers(session, manager, "_")] == ["Under_Score"]


async def test_limit_is_applied(session):
    tenant = await make_tenant(session)
    manager = await make_user(session, tenant, role="admin")
    for i in range(5):
        await make_customer(session, tenant, f"Shop {i}")
    assert len(await repo.find_customers(session, manager, "Shop", limit=3)) == 3


async def test_details_include_contacts_and_latest_ten_interactions(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    await add_contact(session, customer, "Zed Contact")
    await add_contact(session, customer, "Amr Contact")
    now = datetime.now(UTC)
    for day in range(12):
        await add_interaction(session, customer, f"call {day}", now - timedelta(days=day))

    details = await repo.get_customer_details(session, sara, customer.id)
    assert details is not None
    assert details.customer.id == customer.id
    assert [c.full_name for c in details.contacts] == ["Amr Contact", "Zed Contact"]
    assert len(details.interactions) == 10
    assert details.interactions[0].summary == "call 0"  # newest first


async def test_details_are_hidden_without_access(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    omar = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[omar])

    assert await repo.get_customer_details(session, sara, customer.id) is None
    assert await repo.get_customer_details(session, sara, uuid.uuid4()) is None


async def test_get_accessible_customer(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    omar = await make_user(session, tenant)
    customer = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])

    found = await repo.get_accessible_customer(session, sara, customer.id)
    assert found is not None
    assert found.id == customer.id
    assert await repo.get_accessible_customer(session, omar, customer.id) is None
