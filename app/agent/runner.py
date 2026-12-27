import logging
import re
from datetime import UTC, datetime

from pydantic_ai import Agent
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import build_agent
from app.agent.deps import AgentDeps, OutgoingFile
from app.agent.personas import load_role
from app.config import get_settings
from app.db.repositories import chat, memory
from app.db.repositories import customers as customers_repo
from app.db.repositories import saved_reports as saved_repo
from app.db.repositories.audit import log_action, log_usage
from app.documents.from_text import headings_of
from app.limits import get_limits
from app.memory.preferences import extract_preferences
from app.security.identity import CurrentUser
from app.security.rate_limit import message_limiter

logger = logging.getLogger(__name__)

TOO_FAST = "You are sending messages too fast. Please wait a minute and try again."
TOO_LONG = "That message is too long. Please send a shorter one."
FAILED = "Sorry, something went wrong on my side. Please try again in a moment."
MAX_ATTEMPTS = 2
LEAKED = (
    "I could not do that. Please tell me again what you want and when, "
    'for example: "send me my report in 2 minutes".'
)
INTERNAL_WORDS = re.compile(
    r"\b(in_minutes|job_type|one_time_report|daily_report|as_word|client_ids|save_reply_as)\b"
)


def leaks_internals(text: str) -> bool:
    """True when the answer shows tool or field names that the user must never see."""
    return bool(INTERNAL_WORDS.search(text))


def looks_like_tool_call(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith("{") and '"name"' in stripped and '"arguments"' in stripped


async def _run_agent(agent: Agent[AgentDeps, str], text: str, deps: AgentDeps, history: list):
    for attempt in range(1, MAX_ATTEMPTS + 1):
        deps.outbox.clear()
        try:
            result = await agent.run(text, deps=deps, message_history=history)
        except Exception:
            logger.warning("agent run failed (attempt %s)", attempt, exc_info=True)
            continue
        if looks_like_tool_call(result.output):
            logger.warning("model wrote a tool call as text (attempt %s)", attempt)
            continue
        return result
    return None


async def handle_message(
    session: AsyncSession,
    user: CurrentUser,
    text: str,
    outbox: list[OutgoingFile] | None = None,
) -> str:
    """Answer one message. Files made by tools are added to `outbox` for the caller to send."""
    files = outbox if outbox is not None else []
    limits = get_limits()
    if not message_limiter.allow(str(user.id)):
        return TOO_FAST
    if len(text) > limits.max_message_chars:
        return TOO_LONG

    try:
        started = datetime.now(UTC)
        role = load_role(user.role)
        model_name = get_settings().model_name

        conversation = await chat.get_or_create_conversation(
            session, user, limits.conversation_idle_hours
        )
        history = await chat.load_history(session, conversation.id, limits.history_messages)
        memories = await memory.get_memories(session, user.id)

        # 1. Save any lasting preference the user states in this message.
        updates, pref_in, pref_out = await extract_preferences(
            text, role.memory_categories, memories
        )
        for update in updates:
            await memory.set_memory(session, user.id, update.category, update.value)
            memories[update.category] = update.value
            await log_action(session, user, "memory.saved", details={"category": update.category})
        if pref_in or pref_out:
            await log_usage(session, user, model_name, pref_in, pref_out)

        # 2. Answer the message.
        names = [c.name for c in await customers_repo.find_customers(session, user, "", limit=30)]
        deps = AgentDeps(
            session=session,
            user=user,
            role=role,
            memories=memories,
            outbox=files,
            user_text=text,
            client_names=names,
        )
        result = await _run_agent(build_agent(user.role), text, deps, history)
        if result is None:
            files.clear()
            await session.rollback()
            return FAILED
        answer = result.output
        if leaks_internals(answer):
            logger.warning("the answer showed internal names; replaced: %r", answer[:200])
            answer, deps.save_reply_as = LEAKED, None
        if deps.forced_reply:
            answer, deps.save_reply_as = deps.forced_reply, None
        if deps.save_reply_as and (names := headings_of(answer)):
            await saved_repo.save_report(
                session, user, deps.save_reply_as, "Client report", answer, names
            )

        await chat.add_message(session, conversation, "user", text, started)
        await chat.add_message(session, conversation, "assistant", answer, datetime.now(UTC))
        usage = result.usage
        await log_usage(
            session, user, model_name, usage.input_tokens or 0, usage.output_tokens or 0
        )
        await session.commit()
        return answer
    except Exception:
        files.clear()
        await session.rollback()
        logger.exception("handle_message failed for user %s", user.id)
        return FAILED


async def run_prompt(
    session: AsyncSession,
    user: CurrentUser,
    prompt: str,
    deps: AgentDeps,
    history: list | None = None,
) -> str | None:
    """Run the agent once for a job. No rate limit and no preference extraction.

    Returns the answer, or None when the model failed twice.
    """
    result = await _run_agent(build_agent(user.role), prompt, deps, history or [])
    if result is None:
        return None
    usage = result.usage
    await log_usage(
        session, user, get_settings().model_name, usage.input_tokens or 0, usage.output_tokens or 0
    )
    return result.output
