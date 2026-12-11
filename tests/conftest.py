"""Shared test setup.

The database tests use a SEPARATE database (default: integrity_test on the same Postgres
as development). It is created automatically and its tables are dropped and rebuilt at the
start of each test run, so it must never be your real database. Every test runs inside a
transaction that is rolled back, so tests do not affect each other.

Set TEST_DATABASE_URL to use another server. The database name must end with "_test".
If Postgres is not running, the database tests are skipped with a clear message.
"""

import asyncio
import os
import tempfile
from collections.abc import AsyncIterator, Iterator

import asyncpg  # type: ignore[import-untyped]
import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://integrity:integrity@localhost:5432/integrity_test",
)

# Set BEFORE any app module is imported. Forced on purpose: a real .env must never be used
# by tests, so tests can never reach the development database or call real services.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TEST-TOKEN"
os.environ["MODEL_NAME"] = "test-model"
os.environ["MODEL_API_KEY"] = "test-model-key"
os.environ["SEARCH_API_KEY"] = "test-search-key"
os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="integrity-test-files-")  # never output/

import app.db.models  # noqa: F401  (registers all tables)
from app.db.base import Base
from app.security.rate_limit import message_limiter, report_limiter, web_limiter


async def _create_schema() -> None:
    url = make_url(TEST_DATABASE_URL)
    if not (url.database or "").endswith("_test"):
        raise RuntimeError("TEST_DATABASE_URL must point to a database whose name ends with _test")

    # Create the test database if it does not exist yet.
    admin = await asyncpg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        database="postgres",
    )
    try:
        exists = await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", url.database)
        if not exists:
            await admin.execute(f'CREATE DATABASE "{url.database}"')
    finally:
        await admin.close()

    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def database() -> Iterator[str]:
    try:
        asyncio.run(_create_schema())
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(
            f"Postgres is not reachable for the database tests ({type(exc).__name__}). "
            "Run: docker compose up -d"
        )
    yield TEST_DATABASE_URL


@pytest_asyncio.fixture
async def session(database: str) -> AsyncIterator[AsyncSession]:
    """A session inside a transaction that is rolled back after the test.

    Code under test may call commit() or rollback(); those only affect a savepoint.
    """
    engine = create_async_engine(database, poolclass=NullPool)
    async with engine.connect() as connection:
        outer = await connection.begin()
        db_session = AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
        try:
            yield db_session
        finally:
            await db_session.close()
            await outer.rollback()
    await engine.dispose()


@pytest.fixture(autouse=True)
def reset_limiters() -> Iterator[None]:
    """The rate limiters are global, so clear them around every test."""
    for limiter in (message_limiter, web_limiter, report_limiter):
        limiter._events.clear()
    yield
    for limiter in (message_limiter, web_limiter, report_limiter):
        limiter._events.clear()
