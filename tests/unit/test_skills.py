import pytest

from app.agent import skills
from app.agent.personas import RoleConfig, load_role
from app.agent.skills import get_skill, skills_prompt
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


def test_missing_skill_returns_none():
    assert get_skill("does-not-exist") is None


def test_real_skill_has_name_description_and_steps():
    skill = get_skill("market-research")
    assert skill is not None
    assert skill.name == "market-research"
    assert skill.description
    assert "research_client" in skill.body


def test_skills_prompt_lists_the_role_skills():
    prompt = skills_prompt(load_role("account_manager"))
    assert "load_skill" in prompt
    for name in ("market-research", "client-brief", "daily-report"):
        assert f"- {name}:" in prompt


def test_skills_prompt_is_empty_without_skills():
    role = RoleConfig(name="x", tools=[], skills=[])
    assert skills_prompt(role) == ""


def test_skills_prompt_ignores_broken_skill_names():
    role = RoleConfig(name="x", tools=[], skills=["missing-skill"])
    assert skills_prompt(role) == ""


@pytest.fixture
def skills_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "SKILLS_DIR", tmp_path)
    skills._read.cache_clear()
    yield tmp_path
    skills._read.cache_clear()


def _write(skills_dir, name, text):
    folder = skills_dir / name
    folder.mkdir()
    (folder / "SKILL.md").write_text(text, encoding="utf-8")


def test_valid_skill_file_is_loaded(skills_dir):
    _write(skills_dir, "demo", "---\nname: demo\ndescription: Does a demo.\n---\n\n# Steps\n1. Go\n")
    skill = get_skill("demo")
    assert skill is not None
    assert skill.description == "Does a demo."
    assert skill.body.startswith("# Steps")


def test_body_may_contain_dashes(skills_dir):
    _write(skills_dir, "demo", "---\nname: demo\ndescription: d\n---\nline\n---\nmore\n")
    skill = get_skill("demo")
    assert skill is not None
    assert skill.body == "line\n---\nmore"


@pytest.mark.parametrize(
    "text",
    [
        "no header at all",
        "---\nname: [unclosed\n---\nbody",
        "---\nname: other\ndescription: wrong name\n---\nbody",
        "---\nname: demo\n---\nbody",
        "---\nname: demo\ndescription: only header",
    ],
    ids=["no-header", "broken-yaml", "name-mismatch", "no-description", "unclosed-header"],
)
def test_broken_skill_files_are_rejected(skills_dir, text):
    _write(skills_dir, "demo", text)
    assert get_skill("demo") is None
