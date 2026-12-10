"""Small helpers that create test data."""

import itertools
from datetime import datetime
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.deps import AgentDeps
from app.agent.personas import load_role
from app.db.models import Contact, Customer, CustomerAccess, Interaction, Tenant, User
from app.security.identity import CurrentUser

_counter = itertools.count(1)


async def make_tenant(session: AsyncSession, name: str | None = None) -> Tenant:
    tenant = Tenant(name=name or f"Tenant {next(_counter)}")
    session.add(tenant)
    await session.flush()
    return tenant


async def make_user(
    session: AsyncSession,
    tenant: Tenant,
    role: str = "account_manager",
    name: str | None = None,
    active: bool = True,
) -> CurrentUser:
    user = User(
        tenant_id=tenant.id,
        full_name=name or f"User {next(_counter)}",
        role=role,
        is_active=active,
    )
    session.add(user)
    await session.flush()
    return CurrentUser(
        id=user.id,
        tenant_id=tenant.id,
        full_name=user.full_name,
        role=role,
        all_customers=load_role(role).all_customers,
    )


async def make_customer(
    session: AsyncSession,
    tenant: Tenant,
    name: str,
    external_id: str | None = None,
    web_links: dict[str, Any] | None = None,
    assigned_to: list[CurrentUser] | None = None,
) -> Customer:
    customer = Customer(
        tenant_id=tenant.id,
        external_id=external_id or f"C{next(_counter):03d}",
        name=name,
        industry="Retail",
        status="active",
        notes="Some notes",
        web_links=web_links or {},
    )
    session.add(customer)
    await session.flush()
    for user in assigned_to or []:
        session.add(CustomerAccess(user_id=user.id, customer_id=customer.id))
    await session.flush()
    return customer


async def add_contact(session: AsyncSession, customer: Customer, name: str) -> Contact:
    contact = Contact(customer_id=customer.id, full_name=name, job_title="Owner", email="a@b.c")
    session.add(contact)
    await session.flush()
    return contact


async def add_interaction(
    session: AsyncSession, customer: Customer, summary: str, occurred_at: datetime
) -> Interaction:
    interaction = Interaction(
        customer_id=customer.id, kind="call", summary=summary, occurred_at=occurred_at
    )
    session.add(interaction)
    await session.flush()
    return interaction


def make_deps(session: AsyncSession, user: CurrentUser, **kwargs: Any) -> AgentDeps:
    return AgentDeps(session=session, user=user, role=load_role(user.role), **kwargs)


def make_ctx(session: AsyncSession, user: CurrentUser, **kwargs: Any) -> RunContext[AgentDeps]:
    """Build a RunContext[AgentDeps] for direct tool calls in tests."""
    return RunContext(
        deps=make_deps(session, user, **kwargs),
        model=TestModel(),
        usage=RunUsage(),
    )
