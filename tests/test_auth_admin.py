"""Real login flows, CSRF matrix, throttling, sessions, admin management."""

from __future__ import annotations

import asyncio

from fastapi import FastAPI
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.passwords import hash_password, verify_password
from app.auth.sessions import create_session, revoke_user_sessions
from app.models import Session, User
from tests.api_helpers import error_identity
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
    assert error_identity(unknown.json()) == error_identity(wrong.json())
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


async def test_locked_login_skips_argon2_verification(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    """I8: while throttle-locked, login answers 401 without verifying."""
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    calls: list[tuple[str, str]] = []
    real_verify = verify_password

    def spy(password_hash: str, password: str) -> bool:
        calls.append((password_hash, password))
        return real_verify(password_hash, password)

    monkeypatch.setattr("app.api.auth.verify_password", spy)
    async with real_client(app) as client:
        unknown = await login_request(client, "nosuchuser", STRONG_PASSWORD)
        assert unknown.status_code == 401
        assert len(calls) == 1  # dummy-hash verify on the unlocked path
        calls.clear()
        for _ in range(5):
            failed = await login_request(client, "alice", "Wrong-Password-Value-1")
            assert failed.status_code == 401
        calls.clear()
        locked = await login_request(client, "alice", STRONG_PASSWORD)
        assert locked.status_code == 401
        assert locked.json()["code"] == "invalid_credentials"
        assert calls == []
        locked_unknown = await login_request(client, "nosuchuser", STRONG_PASSWORD)
        assert locked_unknown.status_code == 401
        assert calls == []
        app.state.login_throttle.reset()
        unlocked = await login_request(client, "alice", STRONG_PASSWORD)
        assert unlocked.status_code == 200, unlocked.text
        assert len(calls) == 1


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


async def test_bearer_header_never_waives_csrf(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    async with real_client(app) as client:
        # No session cookie and no CSRF: a dummy Bearer header waives
        # nothing (Task 12 may reintroduce an exemption for validated
        # tokens only). The fresh-cookie contract still applies.
        bearer_only = await client.post(
            "/api/v1/workspaces",
            json={"name": "Bearer"},
            headers={"Authorization": "Bearer some-token"},
        )
        assert bearer_only.status_code == 403
        assert bearer_only.json()["code"] == "csrf_invalid"
        assert "dispatch_csrf" in bearer_only.cookies

        # Safe methods still reach the (fail-closed) Task 12 branch.
        bearer_get = await client.get(
            "/api/v1/workspaces", headers={"Authorization": "Bearer some-token"}
        )
        assert bearer_get.status_code == 401
        assert bearer_get.json()["code"] == "unauthorized"

        # Dummy Bearer on login without CSRF -> csrf_invalid.
        sneaky_login = await client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": STRONG_PASSWORD},
            headers={"Authorization": "Bearer some-token"},
        )
        assert sneaky_login.status_code == 403
        assert sneaky_login.json()["code"] == "csrf_invalid"
        assert "dispatch_csrf" in sneaky_login.cookies

        await _login_ok(client, "alice")
        # With a session cookie present, a dummy Bearer header must not
        # waive CSRF either.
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


# --- fix round 1: throttle spoofing, login/reset race, last-admin race --------


async def _wait_for_waiters(session_factory: async_sessionmaker[AsyncSession], count: int) -> None:
    while True:
        async with session_factory() as probe:
            waiting = await probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))
        if waiting is not None and int(waiting) >= count:
            return
        await asyncio.sleep(0)


async def test_rotating_spoofed_xff_does_not_evade_lockout(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    app.state.settings.trusted_proxies = ["10.0.0.0/8"]
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    async with real_client(app) as client:
        for index in range(5):
            await prime_csrf(client)
            failed = await client.post(
                "/api/v1/auth/login",
                json={"username": "alice", "password": "Wrong-Password-Value-1"},
                headers={
                    **csrf_headers(client),
                    "X-Forwarded-For": f"1.1.1.{index}",
                },
            )
            assert failed.status_code == 401
        locked = await login_request(client, "alice", STRONG_PASSWORD)
        assert locked.status_code == 401
        app.state.login_throttle.reset()
        unlocked = await login_request(client, "alice", STRONG_PASSWORD)
        assert unlocked.status_code == 200, unlocked.text


async def test_login_racing_password_reset_leaves_no_live_session(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "root-admin", is_instance_admin=True)
    alice = await create_real_user(db_session, "alice")

    async with session_factory() as holder:
        locked_alice = await holder.scalar(
            select(User).where(User.id == alice.id).with_for_update()
        )
        assert locked_alice is not None

        async with real_client(app) as login_client, real_client(app) as admin_client:
            await _login_ok(admin_client, "root-admin")
            login_task = asyncio.create_task(login_request(login_client, "alice", STRONG_PASSWORD))
            reset_task = asyncio.create_task(
                admin_client.post(
                    f"/api/v1/admin/users/{alice.id}/reset-password",
                    json={"password": RESET_PASSWORD},
                    headers=csrf_headers(admin_client),
                )
            )
            # Both requests are queued on alice's row lock (login first,
            # then reset) while the holder keeps it; releasing the holder
            # lets them serialise in lock order with no sleeps.
            await asyncio.wait_for(_wait_for_waiters(session_factory, 2), timeout=15)
            await holder.commit()
            login_response, reset_response = await asyncio.wait_for(
                asyncio.gather(login_task, reset_task), timeout=15
            )

    assert reset_response.status_code == 200, reset_response.text
    assert login_response.status_code in (200, 401)
    async with session_factory() as db:
        live = await db.scalar(
            select(func.count(Session.id)).where(
                Session.user_id == alice.id, Session.revoked_at.is_(None)
            )
        )
        assert live == 0

    async with real_client(app) as client:
        relogin = await login_request(client, "alice", RESET_PASSWORD)
        assert relogin.status_code == 200, relogin.text


async def test_concurrent_last_admin_demotions_leave_one_admin(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    admin_a = await create_real_user(db_session, "admin-a", is_instance_admin=True)
    admin_b = await create_real_user(db_session, "admin-b", is_instance_admin=True)

    async with session_factory() as holder:
        await holder.execute(text("SELECT pg_advisory_xact_lock(0, 0)"))
        async with real_client(app) as client_a, real_client(app) as client_b:
            await _login_ok(client_a, "admin-a")
            await _login_ok(client_b, "admin-b")
            demote_a = asyncio.create_task(
                client_b.patch(
                    f"/api/v1/admin/users/{admin_a.id}",
                    json={"is_instance_admin": False},
                    headers=csrf_headers(client_b),
                )
            )
            demote_b = asyncio.create_task(
                client_a.patch(
                    f"/api/v1/admin/users/{admin_b.id}",
                    json={"is_instance_admin": False},
                    headers=csrf_headers(client_a),
                )
            )
            # Both patchers passed auth and are queued on the setup
            # advisory lock held by the holder; no sleeps.
            await asyncio.wait_for(_wait_for_waiters(session_factory, 2), timeout=15)
            await holder.commit()
            results = await asyncio.wait_for(asyncio.gather(demote_a, demote_b), timeout=15)

    assert sorted(r.status_code for r in results) == [200, 409]
    loser = next(r for r in results if r.status_code == 409)
    assert loser.json()["code"] == "last_admin"
    async with session_factory() as db:
        effective = await db.scalar(
            select(func.count(User.id)).where(
                User.is_instance_admin.is_(True), User.is_disabled.is_(False)
            )
        )
        assert effective == 1


async def test_change_password_queued_behind_reset_fails_old_verification(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    """Reset commits first; a queued change-password must not overwrite it.

    The controlling transaction holds alice's row lock with the reset hash
    flushed but uncommitted. The change-password request loads alice via
    the auth dependency (stale hash in its identity map), then queues on
    FOR UPDATE. After the reset commits, the locked re-read must see the
    fresh hash: the OLD current password fails (401) and only the reset
    password works afterwards. On round-1 code (no populate_existing) the
    stale hash verifies and change-password overwrites the reset.
    """
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    alice = await create_real_user(db_session, "alice")

    async with real_client(app) as client:
        await _login_ok(client, "alice")
        async with session_factory() as holder:
            locked_alice = await holder.scalar(
                select(User).where(User.id == alice.id).with_for_update()
            )
            assert locked_alice is not None
            locked_alice.password_hash = hash_password(RESET_PASSWORD)
            await revoke_user_sessions(holder, alice.id)
            await holder.flush()  # reset hash present but uncommitted

            change_task = asyncio.create_task(
                client.post(
                    "/api/v1/auth/change-password",
                    json={
                        "current_password": STRONG_PASSWORD,
                        "new_password": OTHER_PASSWORD,
                    },
                    headers=csrf_headers(client),
                )
            )
            await asyncio.wait_for(_wait_for_waiters(session_factory, 1), timeout=15)
            await holder.commit()
            change_response = await asyncio.wait_for(change_task, timeout=15)

        assert change_response.status_code == 401, change_response.text
        assert change_response.json()["code"] == "invalid_credentials"

        chosen = await login_request(client, "alice", OTHER_PASSWORD)
        assert chosen.status_code == 401
        old = await login_request(client, "alice", STRONG_PASSWORD)
        assert old.status_code == 401

    async with real_client(app) as client:
        reset_login = await login_request(client, "alice", RESET_PASSWORD)
        assert reset_login.status_code == 200, reset_login.text

    async with session_factory() as db:
        stored = await db.get(User, alice.id)
        assert stored is not None
        assert verify_password(stored.password_hash, RESET_PASSWORD)
        assert not verify_password(stored.password_hash, OTHER_PASSWORD)
        assert not verify_password(stored.password_hash, STRONG_PASSWORD)
