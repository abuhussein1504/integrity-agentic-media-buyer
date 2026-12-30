from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum
from typing import Any

from app.agent.personas import RoleConfig
from app.security.guards import assert_no_write_tools
from app.tools.client_brief import client_brief
from app.tools.customers import find_customer, get_customer
from app.tools.findings import save_finding
from app.tools.recent_findings import recent_findings
from app.tools.report_to_word import report_to_word
from app.tools.reports import build_report
from app.tools.research_client import research_client
from app.tools.research_clients import research_clients
from app.tools.schedules import create_schedule, list_schedules, stop_schedule
from app.tools.skills import load_skill
from app.tools.web_reader import read_webpage
from app.tools.web_search import search_web


class Capability(IntEnum):
    """What a tool can change. A higher number can change more."""

    READ = 0  # only reads (our database or the public web); changes nothing
    INTERNAL_WRITE = 1  # writes our own database or our own files; never a client system
    EXTERNAL_WRITE = 2  # changes a client system (for example a WordPress site)


@dataclass(frozen=True)
class ToolSpec:
    func: Callable[..., Any]
    capability: Capability


def _spec(func: Callable[..., Any], capability: Capability) -> ToolSpec:
    return ToolSpec(func, capability)


R, W, X = Capability.READ, Capability.INTERNAL_WRITE, Capability.EXTERNAL_WRITE

TOOL_SPECS: dict[str, ToolSpec] = {
    "find_customer": _spec(find_customer, R),
    "get_customer": _spec(get_customer, R),
    "search_web": _spec(search_web, R),
    "read_webpage": _spec(read_webpage, R),
    "recent_findings": _spec(recent_findings, R),
    "load_skill": _spec(load_skill, R),
    "client_brief": _spec(client_brief, R),
    "list_schedules": _spec(list_schedules, R),
    "save_finding": _spec(save_finding, W),
    "research_client": _spec(research_client, W),
    "research_clients": _spec(research_clients, W),
    "build_report": _spec(build_report, W),
    "report_to_word": _spec(report_to_word, W),
    "create_schedule": _spec(create_schedule, W),
    "stop_schedule": _spec(stop_schedule, W),
}

TOOLS: dict[str, Callable[..., Any]] = {name: spec.func for name, spec in TOOL_SPECS.items()}


def tools_for_role(role: RoleConfig) -> list[Callable[..., Any]]:
    """The tools a role may use. Refuses a role that asks for more power than it is allowed.

    Two independent checks, so a mistake in one is caught by the other:
    1. a tool's declared capability may not be above the role's `max_capability`;
    2. a tool declared READ may not have a name that sounds like a write (save, update, publish...).
    """
    unknown = [name for name in role.tools if name not in TOOL_SPECS]
    if unknown:
        raise ValueError(f"role.yaml for {role.name} lists unknown tools: {unknown}")
    try:
        ceiling = Capability[role.max_capability.upper()]
    except KeyError:
        raise ValueError(
            f"role {role.name} has an unknown max_capability: {role.max_capability}"
        ) from None
    too_strong = [n for n in role.tools if TOOL_SPECS[n].capability > ceiling]
    if too_strong:
        raise ValueError(
            f"role {role.name} may only use {ceiling.name.lower()} tools, but lists: {too_strong}"
        )
    assert_no_write_tools([n for n in role.tools if TOOL_SPECS[n].capability == Capability.READ])
    return [TOOL_SPECS[name].func for name in role.tools]
