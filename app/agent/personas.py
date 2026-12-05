from pathlib import Path

import yaml
from pydantic import BaseModel

PERSONAS_DIR = Path(__file__).resolve().parents[2] / "personas"


class RoleConfig(BaseModel):
    name: str
    tools: list[str]
    skills: list[str] = []
    memory_categories: list[str] = []


def load_role(role_name: str) -> RoleConfig:
    path = PERSONAS_DIR / "roles" / role_name / "role.yaml"
    with open(path, encoding="utf-8") as f:
        return RoleConfig.model_validate(yaml.safe_load(f))


def build_instructions(role_name: str) -> str:

    parts = [
        PERSONAS_DIR / "base" / "SOUL.md",
        PERSONAS_DIR / "company" / "SOUL.md",
        PERSONAS_DIR / "roles" / role_name / "SOUL.md",
    ]
    return "\n\n---\n\n".join(p.read_text(encoding="utf-8").strip() for p in parts)
