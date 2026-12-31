"""Focused tests for live runtime access-refusal paths that exist today."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agent.personas import RoleConfig
from app.agent.tool_registry import tools_for_role
from app.bot.handlers import messages as messages_handler
from app.bot.handlers.common import NOT_REGISTERED
from app.security.guards import assert_no_write_tools
from app.security.identity import CurrentUser
from app.tools import customers as customers_tool


class _FakeSessionCtx:
    def __init__(self) -> None:
        self.session = SimpleNamespace()

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return None


async def test_unregistered_or_inactive_user_rejected_before_agent_runs(monkeypatch) -> None:
    """on_text replies NOT_REGISTERED and never calls handle_message when user is None."""
    handle_mock = AsyncMock()
    monkeypatch.setattr(messages_handler, "SessionLocal", _FakeSessionCtx)
    monkeypatch.setattr(messages_handler, "user_from_message", AsyncMock(return_value=None))
    monkeypatch.setattr(messages_handler, "handle_message", handle_mock)

    message = SimpleNamespace(
        from_user=SimpleNamespace(id=999999),
        text="show me client data",
        chat=SimpleNamespace(id=999999),
        answer=AsyncMock(),
    )
    bot = SimpleNamespace()

    await messages_handler.on_text(message, bot)

    message.answer.assert_awaited_once_with(NOT_REGISTERED)
    handle_mock.assert_not_awaited()


async def test_cross_tenant_or_unassigned_customer_denied_with_not_found(monkeypatch) -> None:
    """get_customer returns NOT_FOUND and audits allowed=False when repo denies access."""
    user = CurrentUser(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        full_name="Test Reader",
        role="account_manager",
        all_customers=False,
    )
    target_customer_id = str(uuid.uuid4())
    log_mock = AsyncMock()

    monkeypatch.setattr(customers_tool.repo, "get_customer_details", AsyncMock(return_value=None))
    monkeypatch.setattr(customers_tool, "log_action", log_mock)

    ctx = SimpleNamespace(deps=SimpleNamespace(session=SimpleNamespace(), user=user))
    result = await customers_tool.get_customer(ctx, target_customer_id)

    assert result == {"error": customers_tool.NOT_FOUND}
    log_mock.assert_awaited_once()
    assert log_mock.await_args.kwargs["details"] == {"allowed": False}


def test_read_only_role_tools_for_role_excludes_mutating_tools() -> None:
    """tools_for_role exposes only configured read-only tools and blocks unknown names."""
    read_only_names = [
        "find_customer",
        "get_customer",
        "search_web",
        "read_webpage",
        "load_skill",
        "list_schedules",
    ]
    role = RoleConfig(name="auditor", tools=read_only_names)
    tools = tools_for_role(role)
    registered_names = [fn.__name__ for fn in tools]

    assert registered_names == read_only_names
    assert not {"save_finding", "create_schedule", "stop_schedule"} & set(registered_names)
    assert_no_write_tools(registered_names)

    with pytest.raises(ValueError, match="unknown tools"):
        tools_for_role(RoleConfig(name="bad", tools=["nonexistent_tool"]))


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Known gap: tools_for_role does not enforce capability metadata and "
        "assert_no_write_tools is name-token-only for verb-free mutating tools."
    ),
)
def test_read_only_role_verb_free_mutating_tools_gap() -> None:
    verb_free_mutating = [
        "recent_findings",
        "research_client",
        "research_clients",
        "build_report",
        "client_brief",
        "report_to_word",
    ]
    role = RoleConfig(name="auditor_gap", tools=verb_free_mutating)
    registered_names = [fn.__name__ for fn in tools_for_role(role)]
    with pytest.raises(ValueError, match="not allowed"):
        assert_no_write_tools(registered_names)
