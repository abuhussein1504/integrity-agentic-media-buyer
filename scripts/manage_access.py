import argparse
import asyncio
from datetime import UTC, datetime

from sqlalchemy import delete, select, update

from app.db.models import Invite, User, UserIdentity
from app.db.session import SessionLocal, engine


async def list_all() -> None:
    async with SessionLocal() as session:
        now = datetime.now(UTC)
        rows = await session.execute(
            select(Invite, User.full_name)
            .outerjoin(User, User.id == Invite.used_by_user_id)
            .order_by(Invite.created_at)
        )
        print("INVITES")
        for invite, joined_name in rows.all():
            if invite.used_at is not None:
                status = f"used by {joined_name}"
            elif invite.expires_at < now:
                status = "expired, unused"
            else:
                status = "unused, still valid"
            print(f"  {invite.code[:4]}...  {invite.role:16} {status}")

        rows = await session.execute(
            select(User, UserIdentity.external_id)
            .outerjoin(UserIdentity, UserIdentity.user_id == User.id)
            .order_by(User.full_name)
        )
        print("\nUSERS")
        for user, telegram_id in rows.all():
            print(
                f"  {user.full_name:22} {user.role:16} "
                f"telegram={telegram_id} active={user.is_active}"
            )


async def revoke_unused() -> None:
    async with SessionLocal() as session:
        result = await session.execute(
            delete(Invite).where(Invite.used_at.is_(None)).returning(Invite.id)
        )
        await session.commit()
        print(f"Deleted {len(result.all())} unused invite code(s).")


async def deactivate(telegram_id: str) -> None:
    async with SessionLocal() as session:
        ids = select(UserIdentity.user_id).where(
            UserIdentity.provider == "telegram", UserIdentity.external_id == telegram_id
        )
        result = await session.execute(
            update(User).where(User.id.in_(ids)).values(is_active=False).returning(User.full_name)
        )
        names = [row[0] for row in result.all()]
        await session.commit()
        print(f"Deactivated: {names}" if names else "No user with that Telegram id.")


async def main(args: argparse.Namespace) -> None:
    if args.command == "list":
        await list_all()
    elif args.command == "revoke-unused":
        await revoke_unused()
    else:
        await deactivate(args.telegram_id)
    await engine.dispose()


parser = argparse.ArgumentParser()
sub = parser.add_subparsers(dest="command", required=True)
sub.add_parser("list")
sub.add_parser("revoke-unused")
sub.add_parser("deactivate").add_argument("telegram_id")
asyncio.run(main(parser.parse_args()))
