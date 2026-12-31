import argparse
import asyncio

from app.db.repositories.api_tokens import create_token, find_user_id, revoke_user_tokens
from app.db.session import SessionLocal, engine


async def main(full_name: str, name: str, days: int, revoke: bool) -> None:
    async with SessionLocal() as session:
        user_id = await find_user_id(session, full_name)
        if user_id is None:
            print(f"No active user named '{full_name}'. Run: uv run python -m scripts.check_access")
            return
        if revoke:
            print(f"Revoked {await revoke_user_tokens(session, user_id)} token(s) of {full_name}.")
        else:
            token = await create_token(session, user_id, name, days or None)
            print(f"Token for {full_name}. It is shown ONCE, copy it now:\n\n{token}\n")
            print("Send it as:  Authorization: Bearer <token>")
        await session.commit()
    await engine.dispose()


parser = argparse.ArgumentParser(description="Create or revoke web API tokens for a user.")
parser.add_argument("full_name", help="the user's full name, exactly as in the database")
parser.add_argument("--name", default="web panel", help="a label for the token")
parser.add_argument("--days", type=int, default=90, help="valid for N days (0 = no expiry)")
parser.add_argument("--revoke", action="store_true", help="revoke all tokens of the user instead")
args = parser.parse_args()
asyncio.run(main(args.full_name, args.name, args.days, args.revoke))
