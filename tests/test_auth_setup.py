"""Setup token lifecycle, bootstrap races, fail-closed gate, passwords."""

from __future__ import annotations

import asyncio
import hashlib
import logging

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.passwords import (
    COMMON_PASSWORDS,
    dummy_password_hash,
    hash_password,
    password_policy_reasons,
    verify_password,
)
from app.auth.setup import run_startup_setup_hook
from app.config import Settings
from app.main import DEFAULT_WEB_DIST_DIR, create_app
from app.models import SetupState, User
from tests.api_helpers import error_fields
from tests.auth_helpers import (
    STRONG_PASSWORD,
    bootstrap_request,
    create_real_user,
    csrf_headers,
    login_request,
    prime_csrf,
    real_client,
    seed_setup_completed,
    tokens_from_caplog,
)


def _wire(app: FastAPI, session_factory: async_sessionmaker[AsyncSession]) -> None:
    app.state.session_factory = session_factory


async def _mint(session_factory: async_sessionmaker[AsyncSession], caplog) -> str:
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="dispatch.auth.setup"):
        await run_startup_setup_hook(session_factory)
    tokens = tokens_from_caplog(caplog)
    assert len(tokens) == 1
    return tokens[0]


async def _state(session_factory: async_sessionmaker[AsyncSession]) -> SetupState | None:
    async with session_factory() as db:
        return await db.get(SetupState, 1)


# --- passwords ---------------------------------------------------------------


def test_password_policy_reasons() -> None:
    assert len(COMMON_PASSWORDS) >= 30
    assert password_policy_reasons("short")  # length
    username_reasons = password_policy_reasons("AliceWonder99!!", username="alice")
    assert any("username" in r for r in username_reasons)
    assert any(
        "email" in r for r in password_policy_reasons("BobSmithPass99!!", email="bob@example.com")
    )
    assert any("too common" in r for r in password_policy_reasons("password12345678"))
    assert password_policy_reasons(STRONG_PASSWORD, username="alice") == []


def test_password_max_length_policy_and_schemas() -> None:
    from pydantic import ValidationError

    from app.schemas.admin_users import AdminResetPasswordCreate, AdminUserCreate
    from app.schemas.auth import ChangePasswordCreate, LoginCreate
    from app.schemas.setup import BootstrapCreate

    long_password = "x" * 1025
    assert any("at most 1024" in r for r in password_policy_reasons(long_password))
    builders = [
        lambda: LoginCreate(username="alice", password=long_password),
        lambda: ChangePasswordCreate(current_password=long_password, new_password=STRONG_PASSWORD),
        lambda: ChangePasswordCreate(current_password=STRONG_PASSWORD, new_password=long_password),
        lambda: AdminResetPasswordCreate(password=long_password),
        lambda: BootstrapCreate(
            setup_token="tok",
            username="alice",
            display_name="Alice",
            password=long_password,
        ),
        lambda: AdminUserCreate(username="alice", display_name="Alice", password=long_password),
    ]
    for build in builders:
        with pytest.raises(ValidationError):
            build()
    # Boundary: exactly 1024 chars is schema-valid.
    LoginCreate(username="alice", password="x" * 1024)


async def test_overlong_password_is_422_on_bootstrap_and_admin_create(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    caplog,
) -> None:
    _wire(app, session_factory)
    token = await _mint(session_factory, caplog)
    long_password = "x" * 1025
    async with real_client(app) as client:
        bootstrapped = await bootstrap_request(client, token, password=long_password)
        assert bootstrapped.status_code == 422, bootstrapped.text

    await seed_setup_completed(db_session)
    await create_real_user(db_session, "root-admin", is_instance_admin=True)
    async with real_client(app) as client:
        logged_in = await login_request(client, "root-admin", STRONG_PASSWORD)
        assert logged_in.status_code == 200, logged_in.text
        created = await client.post(
            "/api/v1/admin/users",
            json={
                "username": "alice",
                "display_name": "Alice",
                "password": long_password,
            },
            headers=csrf_headers(client),
        )
        assert created.status_code == 422, created.text


def test_password_hash_roundtrip_and_dummy() -> None:
    hashed = hash_password(STRONG_PASSWORD)
    assert verify_password(hashed, STRONG_PASSWORD)
    assert not verify_password(hashed, "wrong-password-value")
    assert not verify_password(dummy_password_hash(), STRONG_PASSWORD)
    assert not verify_password("not-a-real-hash", STRONG_PASSWORD)


def test_configure_logging_preserves_caplog_handlers(caplog, database_url: str) -> None:
    with caplog.at_level(logging.INFO, logger="dispatch.auth.setup"):
        create_app(Settings(database_url=database_url))
        create_app(Settings(database_url=database_url))
        logging.getLogger("dispatch.auth.setup").info("caplog-probe-marker")
    assert "caplog-probe-marker" in caplog.text


# --- token lifecycle ---------------------------------------------------------


async def test_startup_hook_rotates_and_status_does_not(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="dispatch.auth.setup"):
        await run_startup_setup_hook(session_factory)
        await run_startup_setup_hook(session_factory)
    tokens = tokens_from_caplog(caplog)
    assert len(tokens) == 2
    assert tokens[0] != tokens[1]

    state = await _state(session_factory)
    assert state is not None
    assert state.token_hash == hashlib.sha256(tokens[1].encode()).hexdigest()
    assert state.attempts == 0
    assert state.completed_at is None

    caplog.clear()
    async with real_client(app) as client:
        for _ in range(2):
            response = await client.get("/api/v1/setup/status")
            assert response.status_code == 200
    assert tokens_from_caplog(caplog) == []
    state_after = await _state(session_factory)
    assert state_after is not None and state_after.token_hash == state.token_hash


async def test_status_mints_once_when_missing_and_never_leaks_token(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    assert await _state(session_factory) is None
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="dispatch.auth.setup"):
        async with real_client(app) as client:
            first = await client.get("/api/v1/setup/status")
            minted = tokens_from_caplog(caplog)
            second = await client.get("/api/v1/setup/status")
    assert first.status_code == 200
    assert first.json() == {"needs_admin": True, "setup_completed": False}
    assert len(minted) == 1
    assert minted[0] not in first.text and minted[0] not in second.text
    assert second.json() == {"needs_admin": True, "setup_completed": False}
    assert tokens_from_caplog(caplog) == minted


async def test_setup_budget_nine_failures_then_correct_token_succeeds(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    token = await _mint(session_factory, caplog)
    async with real_client(app) as client:
        await prime_csrf(client)
        for _ in range(9):
            failed = await bootstrap_request(client, "wrong-token-value-here")
            assert failed.status_code == 401
            assert failed.json()["code"] == "invalid_setup_token"
        state = await _state(session_factory)
        assert state is not None and state.attempts == 9 and state.token_hash is not None
        succeeded = await bootstrap_request(client, token)
        assert succeeded.status_code == 201, succeeded.text


async def test_setup_budget_exhaustion_blocks_until_rotation(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    token = await _mint(session_factory, caplog)
    async with real_client(app) as client:
        for _ in range(10):
            failed = await bootstrap_request(client, "wrong-token-value-here")
            assert failed.status_code == 401
        state = await _state(session_factory)
        assert state is not None and state.attempts == 10 and state.token_hash is None
        blocked = await bootstrap_request(client, token)
        assert blocked.status_code == 401
        # Status must not remint an exhausted budget.
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="dispatch.auth.setup"):
            status = await client.get("/api/v1/setup/status")
        assert status.json() == {"needs_admin": True, "setup_completed": False}
        assert tokens_from_caplog(caplog) == []
        state = await _state(session_factory)
        assert state is not None and state.attempts == 10 and state.token_hash is None

    rotated = await _mint(session_factory, caplog)
    assert rotated != token
    async with real_client(app) as client:
        stale = await bootstrap_request(client, token)
        assert stale.status_code == 401
        succeeded = await bootstrap_request(client, rotated)
        assert succeeded.status_code == 201, succeeded.text


# --- bootstrap ----------------------------------------------------------------


async def test_bootstrap_happy_path_me_status_and_post_completion_409(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    token = await _mint(session_factory, caplog)
    async with real_client(app) as client:
        created = await bootstrap_request(client, token)
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["username"] == "root-admin"
        assert body["is_instance_admin"] is True
        assert "dispatch_session" in created.cookies
        assert "dispatch_csrf" in created.cookies

        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["username"] == "root-admin"

        status = await client.get("/api/v1/setup/status")
        assert status.json() == {"needs_admin": False, "setup_completed": True}

    async with session_factory() as db:
        user = await db.scalar(select(User).where(User.username == "root-admin"))
        assert user is not None and user.is_instance_admin
        state = await db.get(SetupState, 1)
        assert state is not None and state.completed_at is not None and state.token_hash is None

    async with real_client(app) as fresh:
        again = await bootstrap_request(fresh, token, username="second-admin")
        assert again.status_code == 409
        assert again.json()["code"] == "setup_completed"


async def test_bootstrap_weak_password_is_422_and_token_survives(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    token = await _mint(session_factory, caplog)
    async with real_client(app) as client:
        weak = await bootstrap_request(client, token, password="short")
        assert weak.status_code == 422
        assert weak.json()["code"] == "password_policy"
        assert "password" in error_fields(weak.json())
        state = await _state(session_factory)
        assert state is not None and state.token_hash is not None and state.attempts == 0
        assert state.completed_at is None
        succeeded = await bootstrap_request(client, token)
        assert succeeded.status_code == 201, succeeded.text


async def test_bootstrap_race_exactly_one_claim_wins(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    token = await _mint(session_factory, caplog)
    async with (
        real_client(app) as first,
        real_client(app) as second,
    ):
        results = await asyncio.gather(
            bootstrap_request(first, token, username="racer-one", display_name="Racer One"),
            bootstrap_request(second, token, username="racer-two", display_name="Racer Two"),
        )
    assert sorted(r.status_code for r in results) == [201, 409]
    loser = next(r for r in results if r.status_code == 409)
    assert loser.json()["code"] == "setup_completed"
    async with session_factory() as db:
        admins = (await db.scalars(select(User).where(User.is_instance_admin.is_(True)))).all()
        assert len(admins) == 1


# --- fail-closed gate ----------------------------------------------------------


async def test_fail_closed_allowlist_until_setup_completes(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    async with real_client(app) as client:
        workspaces = await client.get("/api/v1/workspaces")
        assert workspaces.status_code == 403
        assert workspaces.json()["code"] == "setup_incomplete"
        assert workspaces.headers.get("x-request-id")

        assert (await client.get("/api/v1/healthz")).status_code == 200
        status = await client.get("/api/v1/setup/status")
        assert status.status_code == 200
        assert status.json()["setup_completed"] is False

        csrf = await client.get("/api/v1/auth/csrf")
        assert csrf.status_code == 200
        assert "dispatch_csrf" in csrf.cookies

        spa = await client.get("/some/spa/path")
        # Non-API paths pass the setup gate. With a built frontend they
        # serve the SPA index (Task 8); without one they 404. Never 403.
        expected_spa = 200 if (DEFAULT_WEB_DIST_DIR / "index.html").is_file() else 404
        assert spa.status_code == expected_spa

        login = await login_request(client, "nobody", STRONG_PASSWORD)
        assert login.status_code == 403
        assert login.json()["code"] == "setup_incomplete"

        # The status call above minted exactly one token for this flow.
        minted = tokens_from_caplog(caplog)
        assert len(minted) == 1
        created = await bootstrap_request(client, minted[0])
        assert created.status_code == 201, created.text

    async with real_client(app) as fresh:
        after = await fresh.get("/api/v1/workspaces")
        assert after.status_code == 401
        assert after.json()["code"] == "unauthorized"


async def test_bearer_header_does_not_waive_bootstrap_csrf(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _wire(app, session_factory)
    token = await _mint(session_factory, caplog)
    async with real_client(app) as client:
        sneaky = await client.post(
            "/api/v1/setup/bootstrap",
            json={
                "setup_token": token,
                "username": "root-admin",
                "display_name": "Root Admin",
                "password": STRONG_PASSWORD,
            },
            headers={"Authorization": "Bearer some-token"},
        )
        assert sneaky.status_code == 403
        assert sneaky.json()["code"] == "csrf_invalid"
        assert "dispatch_csrf" in sneaky.cookies
        # Genuine cookie+CSRF flow still works with the same token.
        created = await bootstrap_request(client, token)
        assert created.status_code == 201, created.text


async def test_seeded_completion_marker_alone_opens_gate(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with real_client(app) as client:
        response = await client.get("/api/v1/workspaces")
        assert response.status_code == 401  # gate open, auth required
