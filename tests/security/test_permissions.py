"""Each role gets only its tools, skills and memory categories, and code enforces it."""

import pytest

from app.agent import core
from app.agent.personas import load_role
from app.agent.tool_registry import TOOLS
from app.db.models.user import ROLES
from app.memory.preferences import CATEGORY_HELP
from app.tools.skills import load_skill
from tests.factories import make_ctx, make_tenant, make_user


@pytest.mark.parametrize("role_name", ROLES)
def test_the_agent_has_exactly_the_tools_of_the_role(role_name):
    core.build_agent.cache_clear()
    agent = core.build_agent(role_name)
    assert set(agent._function_toolset.tools) == set(load_role(role_name).tools)
    core.build_agent.cache_clear()


@pytest.mark.parametrize("role_name", ROLES)
def test_role_files_only_use_known_names(role_name):
    role = load_role(role_name)
    assert set(role.tools) <= set(TOOLS)
    assert set(role.memory_categories) <= set(CATEGORY_HELP)
    assert len(role.tools) == len(set(role.tools))  # no duplicates


def test_no_role_can_write_to_the_database_by_free_text_tools():
    """The model has no tool that runs SQL or writes outside findings and audit rows."""
    assert not [name for name in TOOLS if "sql" in name or "delete" in name or "update" in name]


async def test_a_skill_outside_the_role_cannot_be_loaded(session):
    user = await make_user(session, await make_tenant(session))
    ctx = make_ctx(session, user)
    ctx.deps.role = load_role("account_manager").model_copy(update={"skills": []})
    assert "error" in await load_skill(ctx, "market-research")


async def test_a_skill_never_adds_tools(session):
    """Loading a skill returns text only; the role's tool list stays as it was."""
    user = await make_user(session, await make_tenant(session))
    ctx = make_ctx(session, user)
    before = list(ctx.deps.role.tools)
    await load_skill(ctx, "market-research")
    assert ctx.deps.role.tools == before


async def test_all_customers_comes_from_the_role_file_not_from_the_database(session):
    tenant = await make_tenant(session)
    assert (await make_user(session, tenant, role="account_manager")).all_customers is False
    assert (await make_user(session, tenant, role="admin")).all_customers is True
