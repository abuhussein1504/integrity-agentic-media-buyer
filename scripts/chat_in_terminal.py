import asyncio
import sys

from app.agent.core import build_agent
from app.agent.deps import AgentDeps
from app.agent.personas import load_role
from app.db.repositories.users import get_current_user
from app.db.session import SessionLocal, engine


async def main(telegram_id: str) -> None:
    async with SessionLocal() as session:
        user = await get_current_user(session, "telegram", telegram_id)
        if user is None:
            print("Unknown user. Use 900000001 (Sara), 900000002 (Omar) or 900000003 (Lina).")
            return

        agent = build_agent(user.role)
        deps = AgentDeps(session=session, user=user, role=load_role(user.role))
        history: list = []
        print(f"Chatting as {user.full_name} ({user.role}). Type 'exit' to stop.\n")

        while True:
            try:
                text = (await asyncio.to_thread(input, "you> ")).strip()
            except EOFError:
                break
            if text.lower() in {"exit", "quit"}:
                break
            if not text:
                continue
            try:
                result = await agent.run(text, deps=deps, message_history=history)
                history = result.all_messages()
                await session.commit()
                print(f"\nagent> {result.output}\n")
            except Exception as exc:  # show the error, keep the chat alive
                await session.rollback()
                print(f"\n[error] {type(exc).__name__}: {exc}\n")

    await engine.dispose()


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "900000001"))
