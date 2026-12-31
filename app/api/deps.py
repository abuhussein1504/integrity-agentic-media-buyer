import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.api_tokens import user_for_token
from app.db.session import SessionLocal
from app.security.identity import CurrentUser

_chat_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def chat_lock(user: CurrentUser) -> asyncio.Lock:
    """One question at a time per user, as in Telegram."""
    return _chat_locks[str(user.id)]


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def current_user(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> CurrentUser:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, "Missing or invalid token", headers={"WWW-Authenticate": "Bearer"})
    user = await user_for_token(session, token.strip())
    if user is None:
        raise HTTPException(401, "Missing or invalid token", headers={"WWW-Authenticate": "Bearer"})
    await session.commit()  # saves last_used_at
    return user


SessionDep = Annotated[AsyncSession, Depends(get_session)]
UserDep = Annotated[CurrentUser, Depends(current_user)]
