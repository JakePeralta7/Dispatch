"""Operator CLI: python -m app.cli create-admin.

Recovery/first-admin path that never involves the setup token: it refuses
(when an instance admin already exists), marks setup complete, and writes
a system activity row. The password comes from DISPATCH_CLI_PASSWORD or an
interactive getpass prompt, and is never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys

from sqlalchemy import select

from app.activity import record_activity
from app.auth.passwords import hash_password, password_policy_reasons
from app.auth.setup import SETUP_STATE_ID, acquire_setup_lock, get_setup_state, mark_setup_complete
from app.config import Settings
from app.db import create_engine, create_session_factory, init_db
from app.models import SetupState, User


def _read_password() -> str | None:
    from_env = os.environ.get("DISPATCH_CLI_PASSWORD", "")
    if from_env:
        return from_env
    if not sys.stdin.isatty():
        return None
    try:
        return getpass.getpass("Password: ")
    except EOFError, KeyboardInterrupt:
        return None


async def _create_admin(
    database_url: str,
    *,
    username: str,
    display_name: str,
    email: str | None,
    password: str,
) -> int:
    await init_db(database_url)
    engine = create_engine(database_url)
    try:
        factory = create_session_factory(engine)
        async with factory() as db:
            await acquire_setup_lock(db)
            if (
                await db.scalar(select(User.id).where(User.is_instance_admin.is_(True)).limit(1))
                is not None
            ):
                await db.rollback()
                print(
                    "Refusing to create admin: an instance admin already exists.",
                    file=sys.stderr,
                )
                return 2
            reasons = password_policy_reasons(password, username=username, email=email)
            if reasons:
                await db.rollback()
                for reason in reasons:
                    print(f"Password rejected: {reason}", file=sys.stderr)
                return 2
            if await db.scalar(select(User.id).where(User.username == username)) is not None:
                await db.rollback()
                print("Refusing to create admin: that username is already in use.", file=sys.stderr)
                return 2
            user = User(
                username=username,
                email=email,
                display_name=display_name,
                password_hash=hash_password(password),
                is_instance_admin=True,
                is_disabled=False,
            )
            db.add(user)
            await db.flush()
            state = await get_setup_state(db)
            if state is None:
                state = SetupState(id=SETUP_STATE_ID, token_hash=None, attempts=0)
                db.add(state)
                await db.flush()
            mark_setup_complete(state)
            await record_activity(
                db,
                workspace_id=None,
                project_id=None,
                task_id=None,
                actor_id=None,
                verb="setup.admin_created",
                changes={"username": username},
            )
            await db.commit()
    finally:
        await engine.dispose()
    print(f"Created instance admin '{username}'.")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create-admin", help="Create the first instance admin")
    create.add_argument("--username", required=True)
    create.add_argument("--display-name", required=True)
    create.add_argument("--email", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command != "create-admin":  # pragma: no cover - argparse enforces
        return 2
    password = _read_password()
    if password is None:
        print(
            "Refusing to create admin: no password available. Set "
            "DISPATCH_CLI_PASSWORD or run interactively so getpass can prompt.",
            file=sys.stderr,
        )
        return 2
    if not password:
        print("Refusing to create admin: password is empty.", file=sys.stderr)
        return 2
    return asyncio.run(
        _create_admin(
            Settings().database_url,
            username=args.username,
            display_name=args.display_name,
            email=args.email,
            password=password,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
