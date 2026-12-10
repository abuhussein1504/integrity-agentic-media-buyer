import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from app.agent.personas import RoleConfig

logger = logging.getLogger(__name__)

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str


@lru_cache
def _read(name: str) -> Skill | None:
    path = SKILLS_DIR / name / "SKILL.md"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        logger.warning("skill %s has no header", name)
        return None
    try:
        _, front, body = text.split("---", 2)
        meta = yaml.safe_load(front) or {}
    except (ValueError, yaml.YAMLError):
        logger.warning("skill %s has a broken header", name)
        return None
    if meta.get("name") != name or not meta.get("description"):
        logger.warning("skill %s: name or description is wrong", name)
        return None
    return Skill(name=name, description=str(meta["description"]).strip(), body=body.strip())


def get_skill(name: str) -> Skill | None:
    """Return a skill by name. The name is checked, so it cannot point outside skills/."""
    if not NAME_RE.match(name):
        return None
    return _read(name)


def skills_prompt(role: RoleConfig) -> str:
    """The short skill list that goes into the agent instructions."""
    skills = [s for s in (get_skill(n) for n in role.skills) if s is not None]
    if not skills:
        return ""
    lines = [
        "Your skills are step-by-step procedures. When the request matches one, call "
        "load_skill with its name first, then follow its steps. Available skills:"
    ]
    lines += [f"- {s.name}: {s.description}" for s in skills]
    return "\n".join(lines)
