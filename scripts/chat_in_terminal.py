import asyncio
import sys

from app.agent.runner import handle_message
from app.db.repositories.users import get_current_user
from app.db.session import SessionLocal, engine
from app.logging_setup import setup_logging


async def main(telegram_id: str) -> None:
    setup_logging()
    async with SessionLocal() as session:
        user = await get_current_user(session, "telegram", telegram_id)
        if user is None:
            print("Unknown user. Use 900000001 (Sara), 900000002 (Omar) or 900000003 (Lina).")
            return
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
            answer = await handle_message(session, user, text)
            print(f"\nagent> {answer}\n")

    await engine.dispose()


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "900000001"))
