"""The migrations must build exactly the tables the models describe.

This catches the common mistake of changing a model and forgetting `alembic revision`.
It uses its own throw-away database, so it never touches your data.
"""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import asyncpg  # type: ignore[import-untyped]
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db.base import Base
from tests.conftest import TEST_DATABASE_URL

ROOT = Path(__file__).resolve().parents[2]
MIGRATION_DB = "integrity_migration_test"


def _migration_url() -> str:
    return make_url(TEST_DATABASE_URL).set(database=MIGRATION_DB).render_as_string(hide_password=False)


async def _recreate_database() -> None:
    url = make_url(TEST_DATABASE_URL)
    admin = await asyncpg.connect(
        host=url.host, port=url.port, user=url.username, password=url.password, database="postgres"
    )
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{MIGRATION_DB}" WITH (FORCE)')
        await admin.execute(f'CREATE DATABASE "{MIGRATION_DB}"')
    finally:
        await admin.close()


async def _differences() -> list:
    engine = create_async_engine(_migration_url(), poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(
                lambda sync_conn: compare_metadata(
                    MigrationContext.configure(sync_conn), Base.metadata
                )
            )
    finally:
        await engine.dispose()


def test_migrations_create_the_same_schema_as_the_models(database):
    asyncio.run(_recreate_database())
    env = {**os.environ, "DATABASE_URL": _migration_url()}
    done = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]

    differences = asyncio.run(_differences())
    assert differences == [], (
        "The models and the migrations disagree. Run: "
        "uv run alembic revision --autogenerate -m 'describe the change'\n" + repr(differences)
    )
