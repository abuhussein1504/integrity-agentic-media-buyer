import argparse
import asyncio

from sqlalchemy import select

from app.db.models import Customer, CustomerAccess
from app.db.repositories.users import get_current_user
from app.db.session import SessionLocal, engine


async def main(telegram_id: str, client_ids: list[str]) -> None:
    async with SessionLocal() as session:
        user = await get_current_user(session, "telegram", telegram_id)
        if user is None:
            print("Unknown Telegram id. Join with an invite code first.")
            return
        for client_id in client_ids:
            customer = (
                await session.execute(
                    select(Customer).where(
                        Customer.tenant_id == user.tenant_id, Customer.external_id == client_id
                    )
                )
            ).scalar_one_or_none()
            if customer is None:
                print(f"{client_id}: client not found")
                continue
            exists = (
                await session.execute(
                    select(CustomerAccess).where(
                        CustomerAccess.user_id == user.id,
                        CustomerAccess.customer_id == customer.id,
                    )
                )
            ).scalar_one_or_none()
            if exists is None:
                session.add(CustomerAccess(user_id=user.id, customer_id=customer.id))
                print(f"{client_id} ({customer.name}): access granted to {user.full_name}")
            else:
                print(f"{client_id}: already had access")
        await session.commit()
    await engine.dispose()


parser = argparse.ArgumentParser()
parser.add_argument("telegram_id")
parser.add_argument("client_ids", nargs="+")
args = parser.parse_args()
asyncio.run(main(args.telegram_id, args.client_ids))
