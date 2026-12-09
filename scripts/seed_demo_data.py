import sys
import asyncio
import csv
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Contact,
    Customer,
    CustomerAccess,
    Interaction,
    Tenant,
    User,
    UserIdentity,
)
from app.db.session import SessionLocal, engine

DATA = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/demo")
TENANT_NAME = "Demo Media Co"


def read_csv(name: str) -> list[dict[str, str]]:
    with open(DATA / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


async def get_or_create_tenant(session: AsyncSession) -> Tenant:
    tenant = (
        await session.execute(select(Tenant).where(Tenant.name == TENANT_NAME))
    ).scalar_one_or_none()
    if tenant is None:
        tenant = Tenant(name=TENANT_NAME)
        session.add(tenant)
        await session.flush()
    return tenant


async def load_users(session: AsyncSession, tenant: Tenant) -> dict[str, User]:
    users: dict[str, User] = {}
    for row in read_csv("users.csv"):
        identity = (
            await session.execute(
                select(UserIdentity).where(
                    UserIdentity.provider == "telegram",
                    UserIdentity.external_id == row["telegram_id"],
                )
            )
        ).scalar_one_or_none()
        if identity is not None:
            user = await session.get(User, identity.user_id)
            assert user is not None
        else:
            user = User(tenant_id=tenant.id, full_name=row["full_name"], role=row["role"])
            session.add(user)
            await session.flush()
            session.add(
                UserIdentity(user_id=user.id, provider="telegram", external_id=row["telegram_id"])
            )
        users[row["user_key"]] = user
    return users


async def load_customers(
    session: AsyncSession, tenant: Tenant, users: dict[str, User]
) -> dict[str, Customer]:
    customers: dict[str, Customer] = {}
    for row in read_csv("customers.csv"):
        web_links = {
            key: row[key].strip()
            for key in ("website", "facebook", "instagram")
            if (row.get(key) or "").strip()
        }
        customer = (
            await session.execute(
                select(Customer).where(
                    Customer.tenant_id == tenant.id, Customer.external_id == row["external_id"]
                )
            )
        ).scalar_one_or_none()
        if customer is None:
            customer = Customer(
                tenant_id=tenant.id,
                external_id=row["external_id"],
                name=row["name"],
                industry=row["industry"],
                status=row["status"],
                notes=row["notes"],
                web_links=web_links,
            )
            session.add(customer)
            await session.flush()
        else:
            customer.web_links = web_links
        customers[row["external_id"]] = customer

        for key in [k for k in row["assigned_to"].split(";") if k]:
            user = users[key]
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
    return customers


async def load_contacts(session: AsyncSession, customers: dict[str, Customer]) -> None:
    for row in read_csv("contacts.csv"):
        customer = customers[row["customer_external_id"]]
        exists = (
            await session.execute(
                select(Contact).where(
                    Contact.customer_id == customer.id, Contact.full_name == row["full_name"]
                )
            )
        ).scalar_one_or_none()
        if exists is None:
            session.add(
                Contact(
                    customer_id=customer.id,
                    full_name=row["full_name"],
                    job_title=row["job_title"],
                    email=row["email"],
                    phone=row["phone"],
                )
            )


async def load_interactions(
    session: AsyncSession, customers: dict[str, Customer], users: dict[str, User]
) -> None:
    for row in read_csv("interactions.csv"):
        customer = customers[row["customer_external_id"]]
        exists = (
            await session.execute(
                select(Interaction).where(
                    Interaction.customer_id == customer.id,
                    Interaction.summary == row["summary"],
                )
            )
        ).scalar_one_or_none()
        if exists is None:
            session.add(
                Interaction(
                    customer_id=customer.id,
                    user_id=users[row["user_key"]].id,
                    kind=row["kind"],
                    summary=row["summary"],
                    occurred_at=datetime.fromisoformat(row["occurred_at"]),
                )
            )


async def main() -> None:
    async with SessionLocal() as session:
        tenant = await get_or_create_tenant(session)
        users = await load_users(session, tenant)
        customers = await load_customers(session, tenant, users)
        await load_contacts(session, customers)
        await load_interactions(session, customers, users)
        await session.commit()
    await engine.dispose()
    print("Demo data loaded.")


asyncio.run(main())
