from app.tools.resolve import NOT_FOUND, resolve_client
from tests.factories import make_customer, make_deps, make_tenant, make_user


async def test_exact_name_wins_over_partial_matches(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile", "C001", assigned_to=[sara])
    await make_customer(session, tenant, "Nile Bank", "C002", assigned_to=[sara])
    client, error = await resolve_client(make_deps(session, sara), "nile")
    assert error is None and client is not None and client.external_id == "C001"


async def test_exact_client_id_wins(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", "C001", assigned_to=[sara])
    client, _ = await resolve_client(make_deps(session, sara), "C001")
    assert client is not None and client.name == "Nile Foods"


async def test_ambiguous_and_unknown_and_blank(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    await make_customer(session, tenant, "Nile Foods", "C001", assigned_to=[sara])
    await make_customer(session, tenant, "Nile Bank", "C002", assigned_to=[sara])
    deps = make_deps(session, sara)

    client, error = await resolve_client(deps, "Nile")
    assert client is None and error is not None
    assert {m["client_id"] for m in error["matches"]} == {"C001", "C002"}
    assert await resolve_client(deps, "Nobody") == (None, {"error": NOT_FOUND})
    assert await resolve_client(deps, "  ") == (None, {"error": "Please tell me which client."})
