from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.db.models import Invite, User, UserIdentity
from app.db.repositories import users as repo
from tests.factories import make_tenant


async def add_telegram_user(session, tenant, role="account_manager", active=True, telegram_id="111"):
    user = User(tenant_id=tenant.id, full_name="Sara", role=role, is_active=active)
    session.add(user)
    await session.flush()
    session.add(UserIdentity(user_id=user.id, provider="telegram", external_id=telegram_id))
    await session.flush()
    return user


async def test_known_telegram_user_is_found_with_role_settings(session):
    tenant = await make_tenant(session)
    await add_telegram_user(session, tenant, role="general_manager")
    user = await repo.get_current_user(session, "telegram", "111")
    assert user is not None
    assert (user.full_name, user.role, user.tenant_id) == ("Sara", "general_manager", tenant.id)
    assert user.all_customers is True


async def test_normal_role_does_not_see_all_clients(session):
    await add_telegram_user(session, await make_tenant(session))
    user = await repo.get_current_user(session, "telegram", "111")
    assert user is not None
    assert user.all_customers is False


async def test_unknown_telegram_id_gives_none(session):
    await add_telegram_user(session, await make_tenant(session))
    assert await repo.get_current_user(session, "telegram", "999") is None
    assert await repo.get_current_user(session, "email", "111") is None


async def test_inactive_user_gives_none(session):
    await add_telegram_user(session, await make_tenant(session), active=False)
    assert await repo.get_current_user(session, "telegram", "111") is None


async def test_user_whose_role_has_no_role_file_gives_none(session, monkeypatch):
    await add_telegram_user(session, await make_tenant(session))

    def missing(name):
        raise FileNotFoundError(name)

    monkeypatch.setattr(repo, "load_role", missing)
    assert await repo.get_current_user(session, "telegram", "111") is None


async def test_create_invite_makes_a_random_expiring_code(session):
    tenant = await make_tenant(session)
    first = await repo.create_invite(session, tenant.id, "account_manager", hours=24)
    second = await repo.create_invite(session, tenant.id, "account_manager", hours=24)
    assert first.code != second.code
    assert len(first.code) >= 12
    assert first.used_at is None
    assert timedelta(hours=23) < first.expires_at - datetime.now(UTC) <= timedelta(hours=24)


async def test_create_invite_rejects_unknown_roles(session):
    tenant = await make_tenant(session)
    with pytest.raises(ValueError, match="role must be one of"):
        await repo.create_invite(session, tenant.id, "superuser", hours=1)


async def test_redeeming_a_code_creates_the_user_once(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "campaign_manager", hours=1)

    user, result = await repo.redeem_invite(session, invite.code, "777", "  Omar Demo ")
    assert result == "ok"
    assert user is not None
    assert (user.full_name, user.role, user.tenant_id) == ("Omar Demo", "campaign_manager", tenant.id)

    stored = (await session.execute(select(Invite).where(Invite.id == invite.id))).scalar_one()
    assert stored.used_by_user_id == user.id and stored.used_at is not None
    found = await repo.get_current_user(session, "telegram", "777")
    assert found is not None
    assert found.id == user.id


async def test_blank_name_gets_a_default(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "account_manager", hours=1)
    user, _ = await repo.redeem_invite(session, invite.code, "778", "   ")
    assert user is not None
    assert user.full_name == "Telegram user"


async def test_a_code_cannot_be_used_twice(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "account_manager", hours=1)
    await repo.redeem_invite(session, invite.code, "777", "Omar")
    user, result = await repo.redeem_invite(session, invite.code, "888", "Someone else")
    assert (user, result) == (None, "used")
    assert await repo.get_current_user(session, "telegram", "888") is None


async def test_expired_code_is_refused(session):
    tenant = await make_tenant(session)
    invite = await repo.create_invite(session, tenant.id, "account_manager", hours=1)
    invite.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await session.flush()
    assert await repo.redeem_invite(session, invite.code, "777", "Omar") == (None, "expired")


async def test_unknown_code_is_refused(session):
    assert await repo.redeem_invite(session, "nope", "777", "Omar") == (None, "invalid")


async def test_registered_person_is_told_so_and_the_code_stays_unused(session):
    tenant = await make_tenant(session)
    await add_telegram_user(session, tenant, telegram_id="111")
    invite = await repo.create_invite(session, tenant.id, "admin", hours=1)

    user, result = await repo.redeem_invite(session, invite.code, "111", "Sara")
    assert result == "already_registered"
    assert user is not None
    assert user.role == "account_manager"  # an invite cannot change an existing role
    assert invite.used_at is None
