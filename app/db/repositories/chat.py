from datetime import UTC, datetime, timedelta

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, Message
from app.security.identity import CurrentUser

HISTORY_MESSAGE_MAX_CHARS = 1000


async def get_or_create_conversation(
    session: AsyncSession, user: CurrentUser, idle_hours: int
) -> Conversation:
    stmt = (
        select(Conversation)
        .where(Conversation.user_id == user.id, Conversation.tenant_id == user.tenant_id)
        .order_by(Conversation.last_message_at.desc())
        .limit( 1)
    )
    conversation = (await session.execute(stmt)).scalar_one_or_none()
    cutoff = datetime.now(UTC) - timedelta(hours=idle_hours)
    if conversation is None or conversation.last_message_at < cutoff:
        conversation = Conversation(
            tenant_id=user.tenant_id, user_id=user.id, last_message_at=datetime.now(UTC)
        )
        session.add(conversation)
        await session.flush()
    return conversation


def _shorten(text: str) -> str:
    if len(text) <= HISTORY_MESSAGE_MAX_CHARS:
        return text
    return text[:HISTORY_MESSAGE_MAX_CHARS] + " ... (shortened)"


async def load_history(
    session: AsyncSession, conversation_id, limit: int
) -> list[ModelMessage]:
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    rows.reverse()
    while rows and rows[0].role != "user":  # history must start with a user message
        rows.pop(0)

    history: list[ModelMessage] = []
    for row in rows:
        content = _shorten(row.content)
        if row.role == "user":
            history.append(ModelRequest(parts=[UserPromptPart(content=content)]))
        else:
            history.append(ModelResponse(parts=[TextPart(content=content)]))
    return history


async def add_message(
    session: AsyncSession,
    conversation: Conversation,
    role: str,
    content: str,
    at: datetime,
) -> None:
    session.add(
        Message(conversation_id=conversation.id, role=role, content=content, created_at=at)
    )
    conversation.last_message_at = at


async def start_new_conversation(session: AsyncSession, user: CurrentUser) -> Conversation:
    conversation = Conversation(
        tenant_id=user.tenant_id, user_id=user.id, last_message_at=datetime.now(UTC)
    )
    session.add(conversation)
    await session.flush()
    return conversation
