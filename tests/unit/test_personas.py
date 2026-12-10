import pytest

from app.agent.personas import PERSONAS_DIR, build_instructions, load_role
from app.agent.tool_registry import TOOLS, tools_for_role
from app.db.models.user import ROLES

SAFE_TOOLS_FOR_ALL = {"find_customer", "get_customer", "research_client", "load_skill"}


@pytest.mark.parametrize("role_name", ROLES)
def test_every_database_role_has_a_valid_role_file(role_name):
    role = load_role(role_name)
    assert role.name == role_name
    assert SAFE_TOOLS_FOR_ALL <= set(role.tools)
    assert role.memory_categories


def test_only_managers_and_admin_see_all_clients():
    flags = {name: load_role(name).all_customers for name in ROLES}
    assert flags == {
        "account_manager": False,
        "campaign_manager": False,
        "general_manager": True,
        "admin": True,
    }


def test_unknown_role_has_no_role_file():
    with pytest.raises(FileNotFoundError):
        load_role("not_a_role")


@pytest.mark.parametrize("role_name", ROLES)
def test_instructions_are_base_then_company_then_role(role_name):
    text = build_instructions(role_name)
    parts = [
        (PERSONAS_DIR / "base" / "SOUL.md").read_text(encoding="utf-8").strip(),
        (PERSONAS_DIR / "company" / "SOUL.md").read_text(encoding="utf-8").strip(),
        (PERSONAS_DIR / "roles" / role_name / "SOUL.md").read_text(encoding="utf-8").strip(),
    ]
    positions = [text.index(part) for part in parts]
    assert positions == sorted(positions)


def test_tools_for_role_returns_the_listed_tools():
    role = load_role("account_manager")
    assert tools_for_role(role) == [TOOLS[name] for name in role.tools]


def test_tools_for_role_rejects_unknown_tool_names():
    role = load_role("account_manager").model_copy(update={"tools": ["find_customer", "typo_tool"]})
    with pytest.raises(ValueError, match="typo_tool"):
        tools_for_role(role)
