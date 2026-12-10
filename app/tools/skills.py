from typing import Any

from pydantic_ai import RunContext

from app.agent.deps import AgentDeps
from app.agent.skills import get_skill
from app.db.repositories.audit import log_action


async def load_skill(ctx: RunContext[AgentDeps], name: str) -> dict[str, Any]:
    """Load the step-by-step instructions of one of your skills.

    Call this first when the user's request matches a skill from your skill list,
    then follow the steps it returns.

    Args:
        name: The skill name exactly as listed, for example "market-research".
    """
    deps = ctx.deps
    name = name.strip().lower()
    allowed = deps.role.skills
    if name not in allowed:
        return {"error": "That skill is not available to you.", "available": allowed}
    skill = get_skill(name)
    if skill is None:
        return {"error": "That skill could not be loaded."}

    await log_action(
        deps.session, deps.user, "tool.load_skill", details={"skill": name}
    )
    return {"skill": skill.name, "steps": skill.body}
