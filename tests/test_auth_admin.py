"""Real login flows, CSRF matrix, throttling, sessions, admin management."""

from __future__ import annotations

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.sessions import create_session
from tests.auth_helpers import (
    OTHER_PASSWORD,
    STRONG_PASSWORD,
    create_real_user,
    csrf_headers,
    login_request,
    prime_csrf,
    real_client,
    seed_setup_completed,
)

RESET_PASSWORD = "Reset-Password-Value-99!"


def _wire(app: FastAPI, session_factory: async_sessionmaker[AsyncSession]) -> None:
    app.state.session_factory = session_factory


async def _login_ok(client, username: str, password: str = STRONG_PASSWORD) -> None:
    response = await login_request(client, username, password)
    assert response.status_code == 200, response.text


# --- login ---------------------------------------------------------------------


async def test_login_uniform_401_for_unknown_and_wrong_password(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    async with real_client(app) as client:
        unknown = await login_request(client, "nosuchuser", STRONG_PASSWORD)
        wrong = await login_request(client, "alice", "Wrong-Password-Value-1")
    assert unknown.status_code == 401
    assert wrong.status_code == 401
    assert unknown.json() == wrong.json()
    assert unknown.json()["code"] == "invalid_credentials"


async def test_login_throttle_locks_after_five_failures_until_reset(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    async with real_client(app) as client:
        for _ in range(5):
            failed = await login_request(client, "alice", "Wrong-Password-Value-1")
            assert failed.status_code == 401
        locked = await login_request(client, "alice", STRONG_PASSWORD)
        assert locked.status_code == 401
        assert locked.json()["code"] == "invalid_credentials"
        app.state.login_throttle.reset()
        unlocked = await login_request(client, "alice", STRONG_PASSWORD)
        assert unlocked.status_code == 200, unlocked.text


async def test_disabled_user_login_is_403_and_session_is_401(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    disabled = await create_real_user(db_session, "dora", is_disabled=True)
    async with real_client(app) as client:
        login = await login_request(client, "dora", STRONG_PASSWORD)
        assert login.status_code == 403
        assert login.json()["code"] == "account_disabled"

    async with session_factory() as session_db:
        _row, raw_token = await create_session(session_db, disabled)
        await session_db.commit()
    async with real_client(app) as client:
        me = await client.get(
            "/api/v1/auth/me", headers={"Cookie": f"dispatch_session={raw_token}"}
        )
        assert me.status_code == 401
        assert me.json()["code"] == "account_disabled"


# --- CSRF ----------------------------------------------------------------------


async def test_csrf_missing_and_wrong_403_with_fresh_cookie_retryable(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    async with real_client(app) as client:
        await prime_csrf(client)
        missing = await client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": STRONG_PASSWORD},
        )
        assert missing.status_code == 403
        assert missing.json()["code"] == "csrf_invalid"
        assert missing.headers.get("x-request-id")
        assert "dispatch_csrf" in missing.cookies
        # Retry exactly like the frontend client: re-read cookie, echo it.
        retry = await client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": STRONG_PASSWORD},
            headers=csrf_headers(client),
        )
        assert retry.status_code == 200, retry.text

        wrong = await client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": STRONG_PASSWORD},
            headers={"X-CSRF-Token": "bogus-token"},
        )
        assert wrong.status_code == 403
        assert wrong.json()["code"] == "csrf_invalid"
        assert "dispatch_csrf" in wrong.cookies

        # Mutating business routes are covered too, after login.
        blocked = await client.post("/api/v1/workspaces", json={"name": "Nope"})
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "csrf_invalid"
        created = await client.post(
            "/api/v1/workspaces",
            json={"name": "Allowed"},
            headers=csrf_headers(client),
        )
        assert created.status_code == 201, created.text


async def test_bearer_branch_401_and_bearer_header_does_not_waive_cookie_csrf(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    async with real_client(app) as client:
        # No session cookie: the Task 12 bearer seam fails closed (401),
        # and CSRF is skipped for the bearer-shaped request.
        bearer_only = await client.post(
            "/api/v1/workspaces",
            json={"name": "Bearer"},
            headers={"Authorization": "Bearer some-token"},
        )
        assert bearer_only.status_code == 401
        assert bearer_only.json()["code"] == "unauthorized"

        await _login_ok(client, "alice")
        # With a session cookie present, a dummy Bearer header must not
        # waive CSRF: cookie auth takes precedence.
        waived = await client.post(
            "/api/v1/workspaces",
            json={"name": "Waived"},
            headers={"Authorization": "Bearer some-token"},
        )
        assert waived.status_code == 403
        assert waived.json()["code"] == "csrf_invalid"


# --- logout / change password ---------------------------------------------------


async def test_logout_revokes_session_and_change_password_revokes_others(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")

    async with real_client(app) as first, real_client(app) as second:
        await _login_ok(first, "alice")
        await _login_ok(second, "alice")
        assert (await second.get("/api/v1/auth/me")).status_code == 200

        wrong_current = await first.post(
            "/api/v1/auth/change-password",
            json={"current_password": "Wrong-Password-Value-1", "new_password": OTHER_PASSWORD},
            headers=csrf_headers(first),
        )
        assert wrong_current.status_code == 401

        weak = await first.post(
            "/api/v1/auth/change-password",
            json={"current_password": STRONG_PASSWORD, "new_password": "short"},
            headers=csrf_headers(first),
        )
        assert weak.status_code == 422
        assert weak.json()["code"] == "password_policy"

        changed = await first.post(
            "/api/v1/auth/change-password",
            json={"current_password": STRONG_PASSWORD, "new_password": OTHER_PASSWORD},
            headers=csrf_headers(first),
        )
        assert changed.status_code == 200, changed.text

        assert (await first.get("/api/v1/auth/me")).status_code == 200
        assert (await second.get("/api/v1/auth/me")).status_code == 401

        logged_out = await first.post("/api/v1/auth/logout", headers=csrf_headers(first))
        assert logged_out.status_code == 204
        assert (await first.get("/api/v1/auth/me")).status_code == 401

    async with real_client(app) as client:
        old = await login_request(client, "alice", STRONG_PASSWORD)
        assert old.status_code == 401
        new = await login_request(client, "alice", OTHER_PASSWORD)
        assert new.status_code == 200, new.text


async def test_me_requires_authentication(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    async with real_client(app) as client:
        assert (await client.get("/api/v1/auth/me")).status_code == 401
        await _login_ok(client, "alice")
        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["username"] == "alice"
        assert me.json()["is_instance_admin"] is False


# --- admin management ------------------------------------------------------------


async def test_admin_user_management_last_admin_reset_and_disable(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    admin = await create_real_user(db_session, "root-admin", is_instance_admin=True)
    await create_real_user(db_session, "alice")

    async with real_client(app) as alice_client:
        await _login_ok(alice_client, "alice")
        denied = await alice_client.get("/api/v1/admin/users")
        assert denied.status_code == 403

    async with real_client(app) as admin_client:
        await _login_ok(admin_client, "root-admin")

        weak = await admin_client.post(
            "/api/v1/admin/users",
            json={"username": "bob", "display_name": "Bob", "password": "short"},
            headers=csrf_headers(admin_client),
        )
        assert weak.status_code == 422
        assert weak.json()["code"] == "password_policy"

        created = await admin_client.post(
            "/api/v1/admin/users",
            json={
                "username": "bob",
                "display_name": "Bob",
                "password": STRONG_PASSWORD,
                "email": "bob@example.com",
            },
            headers=csrf_headers(admin_client),
        )
        assert created.status_code == 201, created.text
        bob_id = created.json()["id"]
        assert created.json()["is_instance_admin"] is False

        duplicate = await admin_client.post(
            "/api/v1/admin/users",
            json={"username": "bob", "display_name": "Bob", "password": OTHER_PASSWORD},
            headers=csrf_headers(admin_client),
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "username_taken"

        listed = await admin_client.get("/api/v1/admin/users")
        assert listed.status_code == 200
        assert {u["username"] for u in listed.json()["items"]} >= {"bob", "root-admin"}

        missing = await admin_client.patch(
            "/api/v1/admin/users/999999",
            json={"display_name": "Ghost"},
            headers=csrf_headers(admin_client),
        )
        assert missing.status_code == 404

        demote = await admin_client.patch(
            f"/api/v1/admin/users/{admin.id}",
            json={"is_instance_admin": False},
            headers=csrf_headers(admin_client),
        )
        assert demote.status_code == 409
        assert demote.json()["code"] == "last_admin"

        disable_self = await admin_client.patch(
            f"/api/v1/admin/users/{admin.id}",
            json={"is_disabled": True},
            headers=csrf_headers(admin_client),
        )
        assert disable_self.status_code == 409
        assert disable_self.json()["code"] == "last_admin"

        granted = await admin_client.patch(
            f"/api/v1/admin/users/{bob_id}",
            json={"is_instance_admin": True, "display_name": "Bobby"},
            headers=csrf_headers(admin_client),
        )
        assert granted.status_code == 200, granted.text
        assert granted.json()["is_instance_admin"] is True
        assert granted.json()["display_name"] == "Bobby"

        # Reset bob's password: his live session dies, old password dies.
        async with real_client(app) as bob_client:
            await _login_ok(bob_client, "bob")
            assert (await bob_client.get("/api/v1/auth/me")).status_code == 200
            reset = await admin_client.post(
                f"/api/v1/admin/users/{bob_id}/reset-password",
                json={"password": RESET_PASSWORD},
                headers=csrf_headers(admin_client),
            )
            assert reset.status_code == 200, reset.text
            assert (await bob_client.get("/api/v1/auth/me")).status_code == 401
            bob_old = await login_request(bob_client, "bob", STRONG_PASSWORD)
            assert bob_old.status_code == 401
            # login_request primes a fresh (anonymous) CSRF cookie; the
            # session cookie was revoked server-side, so this is a fresh login.
            bob_new = await login_request(bob_client, "bob", RESET_PASSWORD)
            assert bob_new.status_code == 200, bob_new.text

            disabled = await admin_client.patch(
                f"/api/v1/admin/users/{bob_id}",
                json={"is_disabled": True},
                headers=csrf_headers(admin_client),
            )
            assert disabled.status_code == 200, disabled.text
            rejected = await bob_client.get("/api/v1/auth/me")
            assert rejected.status_code == 401
            assert rejected.json()["code"] == "account_disabled"
            bob_login = await login_request(bob_client, "bob", RESET_PASSWORD)
            assert bob_login.status_code == 403
            assert bob_login.json()["code"] == "account_disabled"
