"""CLI create-admin via subprocess: happy path, refusals, password sourcing."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ActivityEvent, SetupState, User
from tests.auth_helpers import STRONG_PASSWORD, create_real_user

_REPO_ROOT = Path(__file__).resolve().parents[1]


async def _run_cli(
    database_url: str,
    *args: str,
    password: str | None = STRONG_PASSWORD,
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": database_url}
    env.pop("DISPATCH_CLI_PASSWORD", None)
    if password is not None:
        env["DISPATCH_CLI_PASSWORD"] = password
    return await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "app.cli", *args],
        cwd=str(_REPO_ROOT),
        env=env,
        input="",  # a pipe (not DEVNULL): stdin.isatty() is False for pipes
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


async def test_cli_creates_first_admin_marks_complete_and_logs_activity(
    database_url: str, session_factory
) -> None:
    result = await _run_cli(
        database_url,
        "create-admin",
        "--username",
        "cli-admin",
        "--display-name",
        "CLI Admin",
    )
    assert result.returncode == 0, result.stderr
    assert "cli-admin" in result.stdout
    assert STRONG_PASSWORD not in result.stdout and STRONG_PASSWORD not in result.stderr

    async with session_factory() as db:
        user = await db.scalar(select(User).where(User.username == "cli-admin"))
        assert user is not None and user.is_instance_admin
        state = await db.get(SetupState, 1)
        assert state is not None and state.completed_at is not None and state.token_hash is None
        event = await db.scalar(
            select(ActivityEvent).where(ActivityEvent.verb == "setup.admin_created")
        )
        assert event is not None
        assert event.actor_id is None
        assert event.workspace_id is None
        assert event.project_id is None and event.task_id is None


async def test_cli_refuses_when_instance_admin_exists(
    database_url: str, db_session: AsyncSession, session_factory
) -> None:
    await create_real_user(db_session, "existing-admin", is_instance_admin=True)
    result = await _run_cli(
        database_url,
        "create-admin",
        "--username",
        "another-admin",
        "--display-name",
        "Another",
    )
    assert result.returncode == 2
    assert "already exists" in result.stderr
    assert STRONG_PASSWORD not in result.stdout and STRONG_PASSWORD not in result.stderr
    async with session_factory() as db:
        count = await db.scalar(select(func.count(User.id)).where(User.is_instance_admin.is_(True)))
        assert count == 1
        assert await db.scalar(select(User).where(User.username == "another-admin")) is None


async def test_cli_refuses_duplicate_email(
    database_url: str, db_session: AsyncSession, session_factory
) -> None:
    await create_real_user(db_session, "email-owner", email="taken@example.com")
    result = await _run_cli(
        database_url,
        "create-admin",
        "--username",
        "cli-admin",
        "--display-name",
        "CLI Admin",
        "--email",
        "taken@example.com",
    )
    assert result.returncode == 2
    assert "email is already in use" in result.stderr
    assert STRONG_PASSWORD not in result.stdout and STRONG_PASSWORD not in result.stderr
    async with session_factory() as db:
        assert await db.scalar(select(User).where(User.username == "cli-admin")) is None


async def test_cli_refuses_without_password_when_non_interactive(
    database_url: str, session_factory
) -> None:
    result = await _run_cli(
        database_url,
        "create-admin",
        "--username",
        "cli-admin",
        "--display-name",
        "CLI Admin",
        password=None,
    )
    assert result.returncode == 2
    assert "DISPATCH_CLI_PASSWORD" in result.stderr
    async with session_factory() as db:
        assert await db.scalar(select(User).where(User.username == "cli-admin")) is None


async def test_cli_rejects_weak_password_without_creating_user(
    database_url: str, session_factory
) -> None:
    result = await _run_cli(
        database_url,
        "create-admin",
        "--username",
        "cli-admin",
        "--display-name",
        "CLI Admin",
        password="short",
    )
    assert result.returncode == 2
    assert "Password rejected" in result.stderr
    async with session_factory() as db:
        assert await db.scalar(select(User).where(User.username == "cli-admin")) is None
