from datetime import date
from functools import lru_cache

from pydantic_ai import Agent, RunContext

from app.agent.deps import AgentDeps
from app.agent.model_provider import build_model
from app.agent.personas import build_instructions, load_role
from app.agent.tool_registry import tools_for_role


@lru_cache
def build_agent(role_name: str) -> Agent[AgentDeps, str]:
    role = load_role(role_name)
    agent: Agent[AgentDeps, str] = Agent(
        build_model(),
        deps_type=AgentDeps,
        instructions=build_instructions(role_name),
        tools=tools_for_role(role),
    )

    @agent.instructions
    def user_context(ctx: RunContext[AgentDeps]) -> str:
        user = ctx.deps.user
        return f"You are talking to {user.full_name} ({user.role}). Today is {date.today().isoformat()}."

    return agent
