import pytest

from app.agent.personas import load_role
from app.agent.skills import get_skill
from app.agent.tool_registry import TOOLS

ROLES = ["account_manager", "campaign_manager", "general_manager", "admin"]


@pytest.mark.parametrize("role_name", ROLES)
def test_role_skills_and_tools_exist(role_name):
    role = load_role(role_name)
    for skill in role.skills:
        assert get_skill(skill) is not None, f"{role_name}: skill {skill} is missing or broken"
    for tool in role.tools:
        assert tool in TOOLS, f"{role_name}: tool {tool} is not registered"


@pytest.mark.parametrize("bad", ["../personas/base/SOUL", "a/b", "", "UPPER", "x" * 80])
def test_skill_name_cannot_escape(bad):
    assert get_skill(bad) is None
