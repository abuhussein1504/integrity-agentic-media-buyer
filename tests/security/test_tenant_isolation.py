"""Companies (tenants) are completely separate, even for managers and admins."""

from app.db.repositories import research as research_repo
from app.db.repositories import users as users_repo
from app.tools import research_client as rc
from app.tools.customers import NOT_FOUND, find_customer, get_customer
from app.tools.recent_findings import recent_findings
from tests.factories import make_ctx, make_customer, make_tenant, make_user


async def two_companies(session):
    acme, rival = await make_tenant(session, "Acme"), await make_tenant(session, "Rival")
    acme_admin = await make_user(session, acme, role="admin")
    rival_admin = await make_user(session, rival, role="admin")
    acme_client = await make_customer(session, acme, "Shared Name", "C001")
    rival_client = await make_customer(session, rival, "Shared Name", "C001")  # same id and name
    return acme_admin, rival_admin, acme_client, rival_client


async def test_admins_only_see_their_own_company(session):
    acme_admin, rival_admin, acme_client, rival_client = await two_companies(session)
    acme_found = await find_customer(make_ctx(session, acme_admin), "")
    rival_found = await find_customer(make_ctx(session, rival_admin), "")
    assert [c["id"] for c in acme_found] == [str(acme_client.id)]
    assert [c["id"] for c in rival_found] == [str(rival_client.id)]


async def test_an_id_from_another_company_is_not_found(session):
    acme_admin, _, _, rival_client = await two_companies(session)
    result = await get_customer(make_ctx(session, acme_admin), str(rival_client.id))
    assert result == {"error": NOT_FOUND}


async def test_research_picks_the_client_of_the_callers_company(session, monkeypatch):
    acme_admin, _, acme_client, _ = await two_companies(session)

    async def nothing(*args, **kwargs):
        return []

    monkeypatch.setattr(rc, "search", nothing)
    ctx = make_ctx(session, acme_admin)
    result = await rc.research_client(ctx, "Shared Name")
    assert result["client"]["client_id"] == "C001"
    assert ctx.deps.research_customer_id == acme_client.id  # not the rival's client with the same name


async def test_findings_do_not_cross_companies(session):
    acme_admin, rival_admin, acme_client, _ = await two_companies(session)
    await research_repo.add_finding(
        session, acme_admin, "T", "S", "https://a.com", None, acme_client.id
    )
    assert (await recent_findings(make_ctx(session, acme_admin)))["count"] == 1
    assert (await recent_findings(make_ctx(session, rival_admin)))["count"] == 0


async def test_an_invite_creates_users_in_the_inviting_company_only(session):
    acme, rival = await make_tenant(session, "Acme2"), await make_tenant(session, "Rival2")
    invite = await users_repo.create_invite(session, acme.id, "account_manager", hours=1)
    user, _ = await users_repo.redeem_invite(session, invite.code, "9001", "New Person")
    assert user is not None
    assert user.tenant_id == acme.id and user.tenant_id != rival.id
