import argparse
import asyncio

from sqlalchemy import text

from app.config import get_settings
from app.db.session import engine

ALL_TABLES = [
    "tenants", "users", "user_identities", "api_tokens", "invites", "customers", "customer_access",
    "contacts", "interactions", "research_findings", "finding_deliveries", "client_profiles", "saved_reports", "files",
    "conversations", "messages", "user_memories", "schedules", "job_runs",
    "audit_log", "usage_log",
]
TEST_TABLES = [
    "messages", "conversations", "user_memories", "research_findings", "finding_deliveries",
    "client_profiles", "saved_reports",
    "files", "schedules", "job_runs", "audit_log", "usage_log",
]
CHAT_TABLES = ["messages", "conversations", "user_memories", "audit_log", "usage_log"]
SCOPES = {"all": ALL_TABLES, "test": TEST_TABLES, "chat": CHAT_TABLES}


async def main(scope: str, yes: bool) -> None:
    if get_settings().app_env != "dev":
        print("Refused: APP_ENV is not 'dev'.")
        return

    tables = SCOPES[scope]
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
    choices=list(SCOPES),
    default="test",
    help=(
        "test = everything the agent produced (chat, memories, findings, files, schedules, "
        "runs, audit, usage); users and clients stay. "
        "all = everything, including users and clients. "
        "chat = only messages, memories, audit and usage."
    ),
)
parser.add_argument("--yes", action="store_true", help="skip the confirmation question")
args = parser.parse_args()
asyncio.run(main(args.scope, args.yes))
