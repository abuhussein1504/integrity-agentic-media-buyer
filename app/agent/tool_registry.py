from collections.abc import Callable
from typing import Any

from app.agent.personas import RoleConfig
from app.tools.client_brief import client_brief
from app.tools.customers import find_customer, get_customer
from app.tools.findings import save_finding
from app.tools.recent_findings import recent_findings
from app.tools.reports import build_report
from app.tools.report_to_word import report_to_word
from app.tools.research_client import research_client
from app.tools.research_clients import research_clients
from app.tools.schedules import create_schedule, list_schedules, stop_schedule
from app.tools.skills import load_skill
from app.tools.web_reader import read_webpage
from app.tools.web_search import search_web

TOOLS: dict[str, Callable[..., Any]] = {
    "find_customer": find_customer,
    "get_customer": get_customer,
    "search_web": search_web,
    "read_webpage": read_webpage,
    "save_finding": save_finding,
    "research_client": research_client,
    "research_clients": research_clients,
    "recent_findings": recent_findings,
    "load_skill": load_skill,
    "build_report": build_report,
    "client_brief": client_brief,
    "report_to_word": report_to_word,
    "create_schedule": create_schedule,
    "list_schedules": list_schedules,
    "stop_schedule": stop_schedule,
}


def tools_for_role(role: RoleConfig) -> list[Callable[..., Any]]:
    unknown = [name for name in role.tools if name not in TOOLS]
    if unknown:
        raise ValueError(f"role.yaml for {role.name} lists unknown tools: {unknown}")
    return [TOOLS[name] for name in role.tools]
