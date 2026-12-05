import asyncio

from sqlalchemy import text

from app.db.session import engine


async def main() -> None:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' ORDER BY table_name"
            )
        )
        names = [r[0] for r in rows]
    for name in names:
        print(name)
    print(f"\n{len(names)} tables (expected 18: our 17 + alembic_version)")
    await engine.dispose()


asyncio.run(main())
