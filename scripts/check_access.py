import asyncio

from sqlalchemy import select

from app.db.models import Customer
from app.db.repositories.customers import find_customers, get_customer_details
from app.db.repositories.users import get_current_user
from app.db.session import SessionLocal, engine

EXPECTED = {
    "900000001": {"Delta Motors", "Nile Foods"},  # Sara
    "900000002": {"Cairo Fitness", "Delta Motors"},  # Omar
    "900000003": set(),  # Lina
}


async def main() -> None:
    async with SessionLocal() as session:
        for telegram_id, expected in EXPECTED.items():
            user = await get_current_user(session, "telegram", telegram_id)
            assert user is not None, f"user {telegram_id} not found"
            found = {c.name for c in await find_customers(session, user, "")}
            print(f"{user.full_name} ({user.role}) sees: {sorted(found) or 'nothing'}")
            assert found == expected, f"wrong access for {user.full_name}"

        # A user must not read a client that is not theirs, even with the right id.
        lina = await get_current_user(session, "telegram", "900000003")
        nile = (
            await session.execute(select(Customer).where(Customer.name == "Nile Foods"))
        ).scalar_one()
        assert lina is not None
        assert await get_customer_details(session, lina, nile.id) is None
        print("Lina cannot open Nile Foods by id: OK")

        # Unknown Telegram id gets no user at all.
        assert await get_current_user(session, "telegram", "123") is None
        print("Unknown Telegram id gets no user: OK")

    await engine.dispose()
    print("\nAll access checks passed.")


asyncio.run(main())
