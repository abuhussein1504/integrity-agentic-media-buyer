import uuid
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Contact, Customer, CustomerAccess, Interaction
from app.security.identity import CurrentUser


@dataclass
class CustomerDetails:
    customer: Customer
    contacts: list[Contact]
    interactions: list[Interaction]


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _allowed_customers(user: CurrentUser):
    """Base query: clients this user may see, always inside their own company."""
    stmt = select(Customer).where(Customer.tenant_id == user.tenant_id)
    if not user.all_customers:
        stmt = stmt.join(CustomerAccess, CustomerAccess.customer_id == Customer.id).where(
            CustomerAccess.user_id == user.id
        )
    return stmt


async def find_customers(
    session: AsyncSession, user: CurrentUser, query: str, limit: int = 10
) -> list[Customer]:
    pattern = f"%{_escape_like(query.strip())}%"
    stmt = (
        _allowed_customers(user)
        .where(
            or_(
                Customer.name.ilike(pattern, escape="\\"),
                Customer.external_id == query.strip(),
            )
        )
        .order_by(Customer.name)
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars().all())


async def get_customer_details(
    session: AsyncSession, user: CurrentUser, customer_id: uuid.UUID
) -> CustomerDetails | None:
    stmt = _allowed_customers(user).where(Customer.id == customer_id)
    customer = (await session.execute(stmt)).scalar_one_or_none()
    if customer is None:
        return None

    contacts = (
        await session.execute(
            select(Contact).where(Contact.customer_id == customer.id).order_by(Contact.full_name)
        )
    ).scalars().all()
    interactions = (
        await session.execute(
            select(Interaction)
            .where(Interaction.customer_id == customer.id)
            .order_by(Interaction.occurred_at.desc())
            .limit(10)
        )
    ).scalars().all()
    return CustomerDetails(customer, list(contacts), list(interactions))


async def get_accessible_customer(
    session: AsyncSession, user: CurrentUser, customer_id: uuid.UUID
) -> Customer | None:
    stmt = _allowed_customers(user).where(Customer.id == customer_id)
    return (await session.execute(stmt)).scalar_one_or_none()
