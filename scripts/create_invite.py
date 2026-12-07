import argparse
import asyncio

from sqlalchemy import select

from app.db.models import Tenant
from app.db.repositories.users import ROLES, create_invite
from app.db.session import SessionLocal, engine


async def main(role: str, hours: int) -> None:
    async with SessionLocal() as session:
        tenant = (
            await session.execute(select(Tenant).order_by(Tenant.created_at).limit(1))
        ).scalar_one_or_none()
        if tenant is None:
            print("No company found. Run: uv run python -m scripts.seed_demo_data")
            return
        invite = await create_invite(session, tenant.id, role, hours)
        await session.commit()
        print(f"Invite code: {invite.code}")
        print(f"Role: {role}. Valid for {hours} hours. Works once.")
        print(f"In Telegram, send to the bot: /join {invite.code}")
    await engine.dispose()


parser = argparse.ArgumentParser()
parser.add_argument("role", choices=ROLES)
parser.add_argument("--hours", type=int, default=24)
args = parser.parse_args()
asyncio.run(main(args.role, args.hours))
