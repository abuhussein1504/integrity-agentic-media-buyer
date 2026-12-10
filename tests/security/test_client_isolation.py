"""A user must never see, research or save anything for a client that is not assigned to them."""

import pytest
from sqlalchemy import select

from app.db.models import ResearchFinding
from app.db.repositories import research as research_repo
from app.security.url_safety import normalize_url
from app.tools import research_client as rc
from app.tools.customers import NOT_FOUND, find_customer, get_customer
from app.tools.findings import save_finding
from app.tools.recent_findings import recent_findings
from tests.factories import make_ctx, make_customer, make_tenant, make_user


@pytest.fixture
async def world(session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant, name="Sara")
    omar = await make_user(session, tenant, name="Omar")
    manager = await make_user(session, tenant, role="general_manager", name="Manager")
    mine = await make_customer(session, tenant, "Nile Foods", "C001", assigned_to=[sara])
    secret = await make_customer(
        session, tenant, "Secret Client", "C002", web_links={"website": "https://secret.example"},
        assigned_to=[omar],
    )
    await research_repo.add_finding(
        session, omar, "Secret: news", "Hidden launch", "https://secret.example/n", None, secret.id
    )
    return {"tenant": tenant, "sara": sara, "omar": omar, "manager": manager,
            "mine": mine, "secret": secret}


async def test_find_customer_does_not_list_other_peoples_clients(session, world):
    ctx = make_ctx(session, world["sara"])
    assert [c["name"] for c in await find_customer(ctx, "")] == ["Nile Foods"]
    assert await find_customer(ctx, "Secret") == []
    assert await find_customer(ctx, "C002") == []  # not even by exact client id


async def test_get_customer_by_guessed_id_is_refused(session, world):
    result = await get_customer(make_ctx(session, world["sara"]), str(world["secret"].id))
    assert result == {"error": NOT_FOUND}


async def test_research_is_refused_and_no_web_call_is_made(session, world, monkeypatch):
    calls = []

    async def spy(*args, **kwargs):
        calls.append(args)
        return []

    monkeypatch.setattr(rc, "search", spy)
    monkeypatch.setattr(rc, "fetch_page", spy)
    for query in ("Secret Client", "C002", "secret"):
        assert await rc.research_client(make_ctx(session, world["sara"]), query) == {
            "error": NOT_FOUND
        }
    assert calls == []


async def test_saved_findings_of_other_clients_are_invisible(session, world):
    ctx = make_ctx(session, world["sara"])
    assert (await recent_findings(ctx))["count"] == 0
    assert await recent_findings(ctx, client="Secret Client") == {"error": NOT_FOUND}


async def test_a_finding_cannot_be_attached_to_someone_elses_client(session, world):
    ctx = make_ctx(session, world["sara"])
    ctx.deps.seen_urls.add(normalize_url("https://news.com/a"))
    result = await save_finding(
        ctx, "T", "S", "https://news.com/a", customer_id=str(world["secret"].id)
    )
    assert result == {"error": NOT_FOUND}
    stored = (await session.execute(select(ResearchFinding))).scalars().all()
    assert [f.topic for f in stored] == ["Secret: news"]  # only the pre-existing one


async def test_denied_and_missing_clients_give_identical_answers(session, world):
    import uuid

    ctx = make_ctx(session, world["sara"])
    assert await get_customer(ctx, str(world["secret"].id)) == await get_customer(
        ctx, str(uuid.uuid4())
    )
    assert await rc.research_client(ctx, "Secret Client") == await rc.research_client(
        ctx, "No Such Client"
    )


async def test_managers_see_all_clients_of_their_company(session, world):
    ctx = make_ctx(session, world["manager"])
    assert {c["name"] for c in await find_customer(ctx, "")} == {"Nile Foods", "Secret Client"}
    assert (await recent_findings(ctx))["count"] == 1


async def test_access_follows_the_assignment(session, world):
    from app.db.models import CustomerAccess

    ctx = make_ctx(session, world["sara"])
    assert await find_customer(ctx, "Secret") == []
    session.add(CustomerAccess(user_id=world["sara"].id, customer_id=world["secret"].id))
    await session.flush()
    assert [c["name"] for c in await find_customer(ctx, "Secret")] == ["Secret Client"]
