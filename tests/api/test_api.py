"""The web API: login with a token, the same tenant and client limits as the bot."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.api import routes
from app.api.deps import get_session
from app.api.main import create_app
from app.db.models import ApiToken, JobRun
from app.db.repositories import api_tokens
from app.db.repositories import files as files_repo
from app.db.repositories import research as research_repo
from app.db.repositories import saved_reports as reports_repo
from app.db.repositories import schedules as schedules_repo
from app.db.repositories.audit import log_action
from tests.factories import add_contact, make_customer, make_tenant, make_user


@pytest_asyncio.fixture
async def client(session) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()

    async def same_session() -> AsyncIterator:
        yield session

    app.dependency_overrides[get_session] = same_session
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def login(session, user, **kwargs) -> dict[str, str]:
    token = await api_tokens.create_token(session, user.id, "test", **kwargs)
    return {"Authorization": f"Bearer {token}"}


# ---- tokens and login --------------------------------------------------------------------------


async def test_health_needs_no_token(client):
    assert (await client.get("/api/v1/health")).json() == {"status": "ok"}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer nope"},
    ],
)
async def test_missing_or_wrong_token_is_401(client, headers):
    response = await client.get("/api/v1/me", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_a_valid_token_shows_who_you_are_and_is_stored_only_as_a_hash(client, session):
    sara = await make_user(session, await make_tenant(session), name="Sara")
    headers = await login(session, sara)
    body = (await client.get("/api/v1/me", headers=headers)).json()
    assert body["full_name"] == "Sara" and body["role"] == "account_manager"
    assert body["sees_all_clients"] is False
    token = headers["Authorization"].removeprefix("Bearer ")
    stored = (await session.execute(select(ApiToken))).scalars().all()
    assert token not in [t.token_hash for t in stored] and token.startswith("imb_")
    assert stored[0].last_used_at is not None


async def test_expired_revoked_and_deactivated_tokens_are_refused(client, session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    expired = await login(session, sara, days=1)
    (await session.execute(select(ApiToken))).scalars().one().expires_at = datetime.now(
        UTC
    ) - timedelta(seconds=1)
    assert (await client.get("/api/v1/me", headers=expired)).status_code == 401

    omar = await make_user(session, tenant)
    revoked = await login(session, omar)
    assert await api_tokens.revoke_user_tokens(session, omar.id) == 1
    assert (await client.get("/api/v1/me", headers=revoked)).status_code == 401

    lina = await make_user(session, tenant, active=False)
    inactive = await login(session, lina)
    assert (await client.get("/api/v1/me", headers=inactive)).status_code == 401


async def test_a_token_follows_the_users_current_role(client, session):
    from sqlalchemy import update

    from app.db.models import User

    sara = await make_user(session, await make_tenant(session))
    headers = await login(session, sara)
    await session.execute(update(User).where(User.id == sara.id).values(role="admin"))
    body = (await client.get("/api/v1/me", headers=headers)).json()
    assert body["role"] == "admin" and body["sees_all_clients"] is True


# ---- clients: the same limits as the bot ----------------------------------------------------------


async def test_clients_are_limited_to_the_users_own_tenant_and_assignments(client, session):
    mine, other = await make_tenant(session), await make_tenant(session)
    sara = await make_user(session, mine)
    await make_customer(
        session, mine, "Nile Foods", assigned_to=[sara], web_links={"website": "https://n.com"}
    )
    await make_customer(session, mine, "Not assigned to Sara")
    await make_customer(session, other, "Other company", assigned_to=[])
    headers = await login(session, sara)

    body = (await client.get("/api/v1/clients", headers=headers)).json()
    assert [c["name"] for c in body] == ["Nile Foods"]
    assert body[0]["web_links"] == {"website": "https://n.com"}
    assert [
        c["name"] for c in (await client.get("/api/v1/clients?q=nile", headers=headers)).json()
    ] == ["Nile Foods"]
    assert (await client.get("/api/v1/clients?q=other", headers=headers)).json() == []


async def test_client_detail_and_404_for_clients_you_cannot_see(client, session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    mine = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    hidden = await make_customer(session, tenant, "Hidden")
    await add_contact(session, mine, "Mona Fathy")
    headers = await login(session, sara)

    detail = (await client.get(f"/api/v1/clients/{mine.id}", headers=headers)).json()
    assert detail["name"] == "Nile Foods"
    assert [c["full_name"] for c in detail["contacts"]] == ["Mona Fathy"]
    assert detail["profile"] is None
    assert (await client.get(f"/api/v1/clients/{hidden.id}", headers=headers)).status_code == 404
    assert (await client.get(f"/api/v1/clients/{uuid.uuid4()}", headers=headers)).status_code == 404
    assert (await client.get("/api/v1/clients/not-a-uuid", headers=headers)).status_code == 422


async def test_findings_follow_client_access(client, session):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    mine = await make_customer(session, tenant, "Nile Foods", assigned_to=[sara])
    hidden = await make_customer(session, tenant, "Hidden")
    await research_repo.add_finding(
        session, sara, "news", "New factory", "https://a.com/1", "T", mine.id
    )
    await research_repo.add_finding(
        session, sara, "news", "Secret", "https://a.com/2", "T", hidden.id
    )
    headers = await login(session, sara)

    rows = (await client.get("/api/v1/findings", headers=headers)).json()
    assert [(r["client_name"], r["summary"]) for r in rows] == [("Nile Foods", "New factory")]
    one = await client.get(f"/api/v1/findings?client_id={mine.id}", headers=headers)
    assert len(one.json()) == 1
    assert (
        await client.get(f"/api/v1/findings?client_id={hidden.id}", headers=headers)
    ).status_code == 404


# ---- reports, schedules, runs, activity, files -----------------------------------------------------


async def test_reports_are_private_to_their_owner(client, session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    mine = await reports_repo.save_report(session, sara, "report", "Daily", "PHP:\n• item", ["PHP"])
    theirs = await reports_repo.save_report(session, omar, "brief", "Omar brief", "secret", ["X"])
    headers = await login(session, sara)

    listing = (await client.get("/api/v1/reports", headers=headers)).json()
    assert [r["title"] for r in listing] == ["Daily"] and "text" not in listing[0]
    assert (await client.get("/api/v1/reports?kind=brief", headers=headers)).json() == []
    detail = (await client.get(f"/api/v1/reports/{mine.id}", headers=headers)).json()
    assert detail["text"] == "PHP:\n• item" and detail["client_names"] == ["PHP"]
    assert (await client.get(f"/api/v1/reports/{theirs.id}", headers=headers)).status_code == 404
    assert (await client.get("/api/v1/reports?kind=bad", headers=headers)).status_code == 422
    assert (await client.get("/api/v1/reports?limit=0", headers=headers)).status_code == 422


async def test_schedules_runs_and_stopping_only_your_own(client, session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    mine, _ = await schedules_repo.create_schedule(
        session, sara, "daily_report", "09:00", "Africa/Cairo", {"as_word": True}
    )
    theirs, _ = await schedules_repo.create_schedule(
        session, omar, "daily_report", "10:00", "Africa/Cairo", {}
    )
    session.add(JobRun(schedule_id=mine.id, period_key="2030-01-01", status="done"))
    session.add(JobRun(schedule_id=mine.id, period_key="2030-01-02:prep", status="done"))
    session.add(JobRun(schedule_id=theirs.id, period_key="2030-01-01", status="done"))
    await session.flush()
    headers = await login(session, sara)

    listing = (await client.get("/api/v1/schedules", headers=headers)).json()
    assert [s["run_time"] for s in listing] == ["09:00"] and listing[0]["as_word"] is True
    assert listing[0]["last_run"]["period"] == "2030-01-01"
    runs = (await client.get("/api/v1/runs", headers=headers)).json()
    assert [r["period"] for r in runs] == ["2030-01-01"]  # not the prepare step, not Omar's

    assert (
        await client.delete(f"/api/v1/schedules/{theirs.id}", headers=headers)
    ).status_code == 404
    assert (await client.delete(f"/api/v1/schedules/{mine.id}", headers=headers)).status_code == 204
    assert (await client.get("/api/v1/schedules", headers=headers)).json() == []
    assert (await client.delete(f"/api/v1/schedules/{mine.id}", headers=headers)).status_code == 404
    activity = (await client.get("/api/v1/activity", headers=headers)).json()
    assert [a["action"] for a in activity] == ["api.stop_schedule"]


async def test_activity_shows_only_your_own_actions(client, session):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    await log_action(session, sara, "tool.search_web", details={"q": "php"})
    await log_action(session, omar, "tool.search_web", details={"q": "secret"})
    headers = await login(session, sara)
    rows = (await client.get("/api/v1/activity", headers=headers)).json()
    assert [r["details"] for r in rows] == [{"q": "php"}]


async def test_files_list_and_download_only_your_own(client, session, tmp_path: Path):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    path = tmp_path / "brief.docx"
    path.write_bytes(b"word-bytes")
    mine = await files_repo.add_file(
        session, sara, None, "client_brief", "Brief.docx", str(path), 10
    )
    other_path = tmp_path / "omar.docx"
    other_path.write_bytes(b"secret")
    theirs = await files_repo.add_file(
        session, omar, None, "client_brief", "O.docx", str(other_path), 6
    )
    gone = await files_repo.add_file(
        session, sara, None, "client_brief", "Gone.docx", str(tmp_path / "x"), 1
    )
    headers = await login(session, sara)

    names = {f["filename"] for f in (await client.get("/api/v1/files", headers=headers)).json()}
    assert names == {"Brief.docx", "Gone.docx"}
    ok = await client.get(f"/api/v1/files/{mine.id}/download", headers=headers)
    assert ok.status_code == 200 and ok.content == b"word-bytes"
    assert "Brief.docx" in ok.headers["content-disposition"]
    assert (
        await client.get(f"/api/v1/files/{theirs.id}/download", headers=headers)
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/files/{gone.id}/download", headers=headers)
    ).status_code == 404
    assert (await client.get(f"/api/v1/files/{mine.id}/download")).status_code == 401


# ---- chat --------------------------------------------------------------------------------------------


async def test_chat_returns_the_reply_and_the_files_the_agent_made(
    client, session, monkeypatch, tmp_path
):
    tenant = await make_tenant(session)
    sara = await make_user(session, tenant)
    path = tmp_path / "report.docx"
    path.write_bytes(b"x")
    record = await files_repo.add_file(session, sara, None, "daily_report", "R.docx", str(path), 1)
    seen = {}

    async def fake_handle(db, user, text, outbox: list[routes.OutgoingFile] | None = None):
        seen.update(user=user, text=text)
        assert outbox is not None
        outbox.append(routes.OutgoingFile(path=path, filename="R.docx"))
        return "Here is your report"

    monkeypatch.setattr(routes, "handle_message", fake_handle)
    headers = await login(session, sara)
    response = await client.post(
        "/api/v1/chat", json={"message": "give me a report"}, headers=headers
    )

    body = response.json()
    assert response.status_code == 200 and body["reply"] == "Here is your report"
    assert [f["id"] for f in body["files"]] == [str(record.id)]
    assert body["files"][0]["download_url"] == f"/api/v1/files/{record.id}/download"
    assert seen["user"].id == sara.id and seen["text"] == "give me a report"


async def test_chat_never_returns_files_that_belong_to_someone_else(
    client, session, monkeypatch, tmp_path
):
    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    path = tmp_path / "omar.docx"
    path.write_bytes(b"x")
    await files_repo.add_file(session, omar, None, "daily_report", "O.docx", str(path), 1)

    async def fake_handle(db, user, text, outbox: list[routes.OutgoingFile] | None = None):
        assert outbox is not None
        outbox.append(routes.OutgoingFile(path=path, filename="O.docx"))
        return "ok"

    monkeypatch.setattr(routes, "handle_message", fake_handle)
    headers = await login(session, sara)
    body = (await client.post("/api/v1/chat", json={"message": "hi"}, headers=headers)).json()
    assert body["files"] == []


@pytest.mark.parametrize("payload", [{}, {"message": ""}, {"message": "x" * 4001}])
async def test_chat_rejects_bad_messages(client, session, payload):
    sara = await make_user(session, await make_tenant(session))
    headers = await login(session, sara)
    assert (await client.post("/api/v1/chat", json=payload, headers=headers)).status_code == 422
    assert (await client.post("/api/v1/chat", json={"message": "hi"})).status_code == 401


async def test_chat_runs_one_message_at_a_time_per_user(session, monkeypatch):
    import asyncio

    tenant = await make_tenant(session)
    sara, omar = await make_user(session, tenant), await make_user(session, tenant)
    running: dict[uuid.UUID, int] = {}
    peak: dict[uuid.UUID, int] = {}

    async def slow(db, user, text, outbox=None):
        running[user.id] = running.get(user.id, 0) + 1
        peak[user.id] = max(peak.get(user.id, 0), running[user.id])
        await asyncio.sleep(0.02)
        running[user.id] -= 1
        return text

    monkeypatch.setattr(routes, "handle_message", slow)
    body = routes.schemas.ChatIn(message="hi")
    # Called directly: one shared test session cannot serve several HTTP requests at once.
    await asyncio.gather(
        *(routes.chat(body, sara, session) for _ in range(3)), routes.chat(body, omar, session)
    )
    assert peak == {sara.id: 1, omar.id: 1}


# ---- cross-origin settings -----------------------------------------------------------------------


async def test_cors_is_off_by_default_and_on_for_the_configured_panel(monkeypatch):
    from types import SimpleNamespace

    from app.api import main

    async def preflight(origins: str):
        monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(api_cors_origins=origins))
        transport = httpx.ASGITransport(app=main.create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.options(
                "/api/v1/me",
                headers={
                    "Origin": "https://panel.example.com",
                    "Access-Control-Request-Method": "GET",
                },
            )

    assert "access-control-allow-origin" not in (await preflight("")).headers
    allowed = await preflight("https://panel.example.com, https://other.com")
    assert allowed.headers["access-control-allow-origin"] == "https://panel.example.com"
    assert "access-control-allow-origin" not in (await preflight("https://other.com")).headers
