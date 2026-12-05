from collections.abc import Callable
from typing import Any

from app.agent.personas import RoleConfig
from app.tools.customers import find_customer, get_customer

TOOLS: dict[str, Callable[..., Any]] = {
    "find_customer": find_customer,
    "get_customer": get_customer,
}


def tools_for_role(role: RoleConfig) -> list[Callable[..., Any]]:
    unknown = [name for name in role.tools if name not in TOOLS]
    if unknown:
        raise ValueError(f"role.yaml for {role.name} lists unknown tools: {unknown}")
    return [TOOLS[name] for name in role.tools]
