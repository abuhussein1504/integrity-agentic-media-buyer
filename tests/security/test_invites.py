"""Invite codes: hard to guess, single use, expiring, and they decide the role."""

import re
from datetime import UTC, datetime, timedelta

from app.db.repositories import users as repo
from tests.factories import make_tenant


async def test_codes_are_long_random_and_url_safe(session):
    tenant = await make_tenant(session)
    codes = {(await repo.create_invite(session, tenant.id, "account_manager", 1)).code for _ in range(50)}
    assert len(codes) == 50
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{12,}", code) for code in codes)


async def test_the_invite_decides_the_role_not_the_person(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "campaign_manager", hours=1)
    user, result = await repo.redeem_invite(session, invite.code, "1", "Someone")
    assert user is not None
    assert (result, user.role, user.all_customers) == ("ok", "campaign_manager", False)


async def test_a_manager_invite_gives_manager_access(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "general_manager", hours=1)
    user, _ = await repo.redeem_invite(session, invite.code, "2", "Boss")
    assert user is not None
    assert user.all_customers is True


async def test_second_use_fails_even_for_the_same_person_after_registering(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "account_manager", hours=1)
    await repo.redeem_invite(session, invite.code, "1", "First")
    user, result = await repo.redeem_invite(session, invite.code, "2", "Second")
    assert (user, result) == (None, "used")


async def test_a_code_that_expires_in_the_past_never_works(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "account_manager", hours=1)
    invite.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    assert (await repo.redeem_invite(session, invite.code, "1", "Late"))[1] == "expired"


async def test_codes_are_case_sensitive(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "account_manager", hours=1)
    swapped = invite.code.swapcase()
    if swapped != invite.code:
        assert (await repo.redeem_invite(session, swapped, "1", "Guess"))[1] == "invalid"


async def test_sql_text_in_a_code_is_just_a_wrong_code(session):
    assert (await repo.redeem_invite(session, "x' OR '1'='1", "1", "Hacker"))[1] == "invalid"
