import argparse
import asyncio

from sqlalchemy import text

from app.config import get_settings
from app.db.session import engine

ALL_TABLES = [
    "tenants", "users", "user_identities", "invites", "customers", "customer_access",
    "contacts", "interactions", "research_findings", "files", "conversations",
    "messages", "user_memories", "schedules", "job_runs", "audit_log", "usage_log",
]
CHAT_TABLES = ["messages", "conversations", "user_memories", "audit_log", "usage_log"]


async def main(scope: str, yes: bool) -> None:
    if get_settings().app_env != "dev":
        print("Refused: APP_ENV is not 'dev'.")
        return

    tables = ALL_TABLES if scope == "all" else CHAT_TABLES
    print(f"Database: {engine.url.render_as_string(hide_password=True)}")
    print(f"Will empty {len(tables)} tables: {', '.join(tables)}")
    if not yes and input("Type RESET to continue: ").strip() != "RESET":
        print("Cancelled.")
        return

    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE TABLE {', '.join(tables)}"))
    print("Done.")
    await engine.dispose()


parser = argparse.ArgumentParser()
parser.add_argument(
    "--scope",
    choices=["chat", "all"],
    default="chat",
    help="chat = messages, memories, audit and usage only. all = everything, including users and clients.",
)
parser.add_argument("--yes", action="store_true", help="skip the confirmation question")
args = parser.parse_args()
asyncio.run(main(args.scope, args.yes))
