import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.agent import tool_registry
from app.agent.personas import RoleConfig
from app.agent.tool_registry import TOOL_SPECS, TOOLS, Capability, ToolSpec, tools_for_role
from app.security.approval import (
    ApprovalContract,
    ApprovalError,
    content_hash,
    verify_approval,
)


def role(tools: list[str], max_capability: str = "internal_write") -> RoleConfig:
    return RoleConfig(name="t", tools=tools, max_capability=max_capability)


def test_every_tool_has_a_declared_capability():
    assert set(TOOLS) == set(TOOL_SPECS)
    assert all(isinstance(spec.capability, Capability) for spec in TOOL_SPECS.values())


def test_no_tool_changes_a_client_system_yet():
    assert not [n for n, s in TOOL_SPECS.items() if s.capability == Capability.EXTERNAL_WRITE]


def test_a_read_only_role_cannot_get_a_writing_tool():
    assert len(tools_for_role(role(["search_web", "client_brief"], "read"))) == 2
    with pytest.raises(ValueError, match="may only use read tools"):
        tools_for_role(role(["search_web", "save_finding"], "read"))


def test_the_default_ceiling_blocks_client_system_writes(monkeypatch):
    fake = ToolSpec(lambda: None, Capability.EXTERNAL_WRITE)
    monkeypatch.setitem(TOOL_SPECS, "push_page", fake)
    with pytest.raises(ValueError, match="may only use internal_write tools"):
        tools_for_role(role(["push_page"]))
    assert tools_for_role(role(["push_page"], "external_write")) == [fake.func]


def test_a_tool_labelled_read_but_named_like_a_write_is_refused(monkeypatch):
    monkeypatch.setitem(TOOL_SPECS, "wp_publish_post", ToolSpec(lambda: None, Capability.READ))
    with pytest.raises(ValueError, match="not allowed for read-only"):
        tools_for_role(role(["wp_publish_post"]))


def test_unknown_tool_and_unknown_ceiling_are_refused():
    with pytest.raises(ValueError, match="unknown tools"):
        tools_for_role(role(["nope"]))
    with pytest.raises(ValueError, match="unknown max_capability"):
        tools_for_role(role(["search_web"], "root"))


def test_every_real_role_loads_with_its_declared_tools():
    from app.agent.personas import PERSONAS_DIR, load_role

    for path in (PERSONAS_DIR / "roles").iterdir():
        assert tools_for_role(load_role(path.name))


def test_registry_module_still_exposes_the_function_map():
    assert tool_registry.TOOLS["search_web"] is TOOL_SPECS["search_web"].func


# ---- approval contracts ----------------------------------------------------------------------


PLAN = uuid.uuid4()
NOW = datetime(2030, 1, 1, tzinfo=UTC)


def contract(**changes) -> ApprovalContract:
    base = {
        "plan_id": PLAN,
        "plan_version": 3,
        "before_hash": content_hash("<h1>Old title</h1>"),
        "approved_by": uuid.uuid4(),
        "approved_at": NOW,
        "expires_at": NOW + timedelta(days=1),
    }
    return ApprovalContract(**{**base, **changes})


def check(c, **changes):
    args = {
        "plan_id": PLAN,
        "current_plan_version": 3,
        "current_content": "<h1>Old title</h1>",
        "now": NOW + timedelta(hours=1),
    }
    verify_approval(c, **{**args, **changes})


def test_a_matching_approval_passes():
    check(contract())


@pytest.mark.parametrize(
    "c, changes, message",
    [
        (None, {}, "no approval"),
        (contract(), {"plan_id": uuid.uuid4()}, "different plan"),
        (contract(), {"current_plan_version": 4}, "plan changed"),
        (contract(), {"current_content": "<h1>Edited by someone</h1>"}, "target changed"),
        (contract(), {"now": NOW + timedelta(days=2)}, "expired"),
    ],
)
def test_a_stale_or_missing_approval_is_refused(c, changes, message):
    with pytest.raises(ApprovalError, match=message):
        check(c, **changes)


def test_an_approval_without_expiry_never_expires_but_still_checks_the_rest():
    check(contract(expires_at=None), now=NOW + timedelta(days=3650))
    with pytest.raises(ApprovalError, match="plan changed"):
        check(contract(expires_at=None), current_plan_version=9)


def test_the_hash_ignores_line_endings_and_trailing_spaces_only():
    assert content_hash("a  \r\nb\r\n") == content_hash("a\nb")
    assert content_hash("a\nb") != content_hash("a\nB")
