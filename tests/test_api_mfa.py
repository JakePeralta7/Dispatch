"""MFA, session management and security-audit API flows (real auth + Postgres)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth import totp
from app.auth.sessions import create_session
from app.models import MfaRecoveryCode, SecurityEvent, UserMfa
from tests.auth_helpers import (
    STRONG_PASSWORD,
    create_real_user,
    csrf_headers,
    login_request,
    real_client,
    seed_setup_completed,
)

FIXED_NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
TEST_SETTINGS_KEY = SecretStr("mfa-api-test-settings-key-" + "k" * 32)


@pytest.fixture(autouse=True)
def _mfa_settings_key(app: FastAPI) -> None:
    """MFA needs the bootstrap encryption key; env cleanup removes it."""
    app.state.settings.settings_key = TEST_SETTINGS_KEY
    bootstrap = getattr(app.state, "bootstrap_settings", None)
    if bootstrap is not None:
        bootstrap.settings_key = TEST_SETTINGS_KEY


def _wire(app: FastAPI, session_factory: async_sessionmaker[AsyncSession]) -> None:
    app.state.session_factory = session_factory


async def _login(client: httpx.AsyncClient, username: str, password: str = STRONG_PASSWORD):
    response = await login_request(client, username, password)
    return response


def _code(secret: str, *, at: datetime = FIXED_NOW, offset: int = 0) -> str:
    return totp.totp(secret, at, offset_steps=offset)


async def _enroll(client: httpx.AsyncClient) -> tuple[str, list[str]]:
    started = await client.post("/api/v1/auth/mfa/enroll", headers=csrf_headers(client))
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    verified = await client.post(
        "/api/v1/auth/mfa/enroll/verify",
        json={"code": _code(secret)},
        headers=csrf_headers(client),
    )
    assert verified.status_code == 200, verified.text
    return secret, verified.json()["recovery_codes"]


async def _events(db: AsyncSession, event_type: str | None = None) -> list[SecurityEvent]:
    stmt = select(SecurityEvent).order_by(SecurityEvent.id)
    if event_type is not None:
        stmt = stmt.where(SecurityEvent.event_type == event_type)
    return list((await db.scalars(stmt)).all())


async def test_mfa_enroll_challenge_recovery_and_disable(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    alice = await create_real_user(db_session, "alice")
    monkeypatch.setattr("app.api.mfa.utcnow", lambda: FIXED_NOW)

    async with real_client(app) as client:
        assert (await _login(client, "alice")).status_code == 200
        status = await client.get("/api/v1/auth/mfa")
        assert status.json()["enabled"] is False
        secret, codes = await _enroll(client)
        assert len(codes) == 10
        after = await client.get("/api/v1/auth/mfa")
        assert after.json()["enabled"] is True
        assert after.json()["recovery_codes_remaining"] == 10

        regenerated = await client.post(
            "/api/v1/auth/mfa/recovery-codes",
            json={"password": STRONG_PASSWORD},
            headers=csrf_headers(client),
        )
        assert regenerated.status_code == 200, regenerated.text
        fresh_codes = regenerated.json()["recovery_codes"]
        assert len(fresh_codes) == 10
        assert set(fresh_codes).isdisjoint(codes)

    async with real_client(app) as pending:
        login = await _login(pending, "alice")
        assert login.status_code == 200
        assert login.json()["mfa_required"] is True
        assert login.json()["user"] is None
        assert (await pending.get("/api/v1/auth/me")).status_code == 401
        assert (await pending.get("/api/v1/auth/mfa")).json()["pending_challenge"] is True
        wrong = await pending.post(
            "/api/v1/auth/mfa/challenge",
            json={"code": "000000"},
            headers=csrf_headers(pending),
        )
        assert wrong.status_code == 400
        assert wrong.json()["code"] == "invalid_mfa_code"
        used = fresh_codes[0]
        old_cookie = pending.cookies.get("dispatch_session")
        assert old_cookie is not None
        passed = await pending.post(
            "/api/v1/auth/mfa/challenge",
            json={"code": used},
            headers=csrf_headers(pending),
        )
        assert passed.status_code == 200, passed.text
        assert passed.json()["method"] == "recovery"
        assert passed.json()["recovery_codes_remaining"] == 9
        assert (await pending.get("/api/v1/auth/me")).status_code == 200
        # The pre-MFA cookie was rotated and must not authenticate.
        async with real_client(app) as stale:
            replayed = await stale.get(
                "/api/v1/auth/me", headers={"Cookie": f"dispatch_session={old_cookie}"}
            )
            assert replayed.status_code == 401

    async with real_client(app) as replay:
        assert (await _login(replay, "alice")).json()["mfa_required"] is True
        replayed = await replay.post(
            "/api/v1/auth/mfa/challenge",
            json={"code": used},
            headers=csrf_headers(replay),
        )
        assert replayed.status_code == 400
        assert replayed.json()["code"] == "invalid_mfa_code"

    async with real_client(app) as owner:
        await _login(owner, "alice")
        # This is a TOTP-pending session at FIXED_NOW; the code from the
        # enrollment step is a replay, the next step is fresh.
        challenged = await owner.post(
            "/api/v1/auth/mfa/challenge",
            json={"code": _code(secret)},
            headers=csrf_headers(owner),
        )
        assert challenged.status_code == 400
        next_step = await owner.post(
            "/api/v1/auth/mfa/challenge",
            json={"code": _code(secret, offset=1)},
            headers=csrf_headers(owner),
        )
        assert next_step.status_code == 200, next_step.text
        disabled = await owner.post(
            "/api/v1/auth/mfa/disable",
            json={"password": STRONG_PASSWORD, "code": fresh_codes[1]},
            headers=csrf_headers(owner),
        )
        assert disabled.status_code == 204, disabled.text
        final = await owner.get("/api/v1/auth/mfa")
        assert final.json()["enabled"] is False

    assert await db_session.scalar(select(UserMfa).where(UserMfa.user_id == alice.id)) is None
    assert (
        await db_session.scalar(select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == alice.id))
        is None
    )


async def test_mfa_enforcement_grace_and_restricted_session(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    bob_user = await create_real_user(db_session, "bob")
    await create_real_user(db_session, "root-admin", is_instance_admin=True)
    monkeypatch.setattr("app.api.mfa.utcnow", lambda: FIXED_NOW)
    settings = app.state.settings
    settings.mfa_enforcement = "admins"
    settings.mfa_grace_days = 0

    # admins-only policy leaves a normal member alone
    async with real_client(app) as bob_client:
        login = await _login(bob_client, "bob")
        assert login.status_code == 200
        assert login.json()["mfa_setup_required"] is False
        assert (await bob_client.get("/api/v1/projects")).status_code == 200

    async with real_client(app) as admin:
        login = await _login(admin, "root-admin")
        assert login.status_code == 200
        assert login.json()["mfa_setup_required"] is True
        assert (await admin.get("/api/v1/auth/me")).status_code == 200
        blocked = await admin.get("/api/v1/projects")
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "mfa_setup_required"
        secret, _codes = await _enroll(admin)
        assert secret
        unblocked = await admin.get("/api/v1/projects")
        assert unblocked.status_code == 200

    # Grace window: a first login under the policy records the start; after
    # it lapses the next login is restricted.
    settings.mfa_enforcement = "all"
    settings.mfa_grace_days = 7
    async with real_client(app) as bob_client:
        first = await _login(bob_client, "bob")
        assert first.status_code == 200
        assert first.json()["mfa_setup_required"] is False
        assert first.json()["mfa_grace_expires_at"] is not None
    row = await db_session.scalar(select(UserMfa).where(UserMfa.user_id == bob_user.id))
    assert row is not None and row.grace_started_at is not None
    row.grace_started_at = FIXED_NOW - timedelta(days=8)
    await db_session.commit()
    async with real_client(app) as bob_client:
        second = await _login(bob_client, "bob")
        assert second.status_code == 200
        assert second.json()["mfa_setup_required"] is True
        assert (await bob_client.get("/api/v1/projects")).status_code == 403


async def test_admin_can_reset_mfa_and_sessions(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    admin = await create_real_user(db_session, "root-admin", is_instance_admin=True)
    alice = await create_real_user(db_session, "alice")
    monkeypatch.setattr("app.api.mfa.utcnow", lambda: FIXED_NOW)

    async with real_client(app) as alice_client:
        await _login(alice_client, "alice")
        await _enroll(alice_client)
        assert (await alice_client.get("/api/v1/auth/mfa")).json()["enabled"] is True

    async with real_client(app) as admin_client:
        await _login(admin_client, "root-admin")
        listed = await admin_client.get(f"/api/v1/admin/users/{alice.id}/sessions")
        assert listed.status_code == 200
        assert len(listed.json()["items"]) >= 1
        revoked = await admin_client.post(
            f"/api/v1/admin/users/{alice.id}/sessions/revoke-all",
            headers=csrf_headers(admin_client),
        )
        assert revoked.status_code == 204
        reset = await admin_client.post(
            f"/api/v1/admin/users/{alice.id}/mfa/reset",
            headers=csrf_headers(admin_client),
        )
        assert reset.status_code == 204
        # Revoking the admin's own sessions through the admin mirror clears
        # its cookies too.
        own = await admin_client.post(
            f"/api/v1/admin/users/{admin.id}/sessions/revoke-all",
            headers=csrf_headers(admin_client),
        )
        assert own.status_code == 204
        assert (await admin_client.get("/api/v1/auth/me")).status_code == 401

    async with real_client(app) as alice_client:
        assert (await alice_client.get("/api/v1/auth/me")).status_code == 401
        login = await _login(alice_client, "alice")
        assert login.status_code == 200
        assert login.json()["mfa_required"] is False
        assert (await alice_client.get("/api/v1/auth/mfa")).json()["enabled"] is False

    assert admin.id != alice.id


async def test_session_listing_and_revocation(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    alice = await create_real_user(db_session, "alice")

    async with real_client(app) as first, real_client(app) as second:
        assert (await _login(first, "alice")).status_code == 200
        assert (await _login(second, "alice")).status_code == 200
        # An idle-expired row no longer authenticates and must not be listed.
        idle, _raw = await create_session(db_session, alice)
        idle.last_seen_at = datetime.now(UTC) - timedelta(hours=13)
        await db_session.commit()
        listed = await first.get("/api/v1/auth/sessions")
        assert listed.status_code == 200
        items = listed.json()["items"]
        assert len(items) == 2
        assert sum(1 for item in items if item["is_current"]) == 1
        other = next(item for item in items if not item["is_current"])

        revoked = await first.delete(
            f"/api/v1/auth/sessions/{other['id']}", headers=csrf_headers(first)
        )
        assert revoked.status_code == 204
        assert (await second.get("/api/v1/auth/me")).status_code == 401

        revoke_others = await first.post(
            "/api/v1/auth/sessions/revoke-others", headers=csrf_headers(first)
        )
        assert revoke_others.status_code == 204
        assert len((await first.get("/api/v1/auth/sessions")).json()["items"]) == 1
        revoke_all = await first.post(
            "/api/v1/auth/sessions/revoke-all", headers=csrf_headers(first)
        )
        assert revoke_all.status_code == 204
        assert (await first.get("/api/v1/auth/me")).status_code == 401


async def test_security_events_admin_query_filters_export_and_token_denial(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "root-admin", is_instance_admin=True)
    await create_real_user(db_session, "alice")

    async with real_client(app) as anonymous:
        failed = await _login(anonymous, "alice", "Wrong-Password-Value-1")
        assert failed.status_code == 401

    async with real_client(app) as alice:
        assert (await _login(alice, "alice")).status_code == 200
        token_response = await alice.post(
            "/api/v1/auth/tokens",
            json={"name": "audit-test", "scopes": ["read"]},
            headers=csrf_headers(alice),
        )
        assert token_response.status_code == 201, token_response.text
        raw_token = token_response.json()["token"]
        denied = await alice.get(
            "/api/v1/auth/sessions", headers={"Authorization": f"Bearer {raw_token}"}
        )
        assert denied.status_code == 403
        assert denied.json()["code"] == "scope_forbidden"

    async with real_client(app) as admin:
        await _login(admin, "root-admin")
        page = await admin.get("/api/v1/admin/security-events", params={"limit": 1})
        assert page.status_code == 200
        body = page.json()
        assert len(body["items"]) == 1
        assert body["next_before_id"] is not None
        older = await admin.get(
            "/api/v1/admin/security-events",
            params={"limit": 1, "before_id": body["next_before_id"]},
        )
        assert older.status_code == 200
        assert older.json()["items"][0]["id"] < body["items"][0]["id"]

        failures = await admin.get(
            "/api/v1/admin/security-events",
            params={"event_type": "auth.login", "outcome": "failure"},
        )
        assert failures.status_code == 200
        assert failures.json()["items"]
        assert all(item["event_type"] == "auth.login" for item in failures.json()["items"])
        assert all(item["outcome"] == "failure" for item in failures.json()["items"])

        export_csv = await admin.get(
            "/api/v1/admin/security-events/export", params={"format": "csv"}
        )
        assert export_csv.status_code == 200
        assert export_csv.headers["content-type"].startswith("text/csv")
        assert "attachment;" in export_csv.headers["content-disposition"]
        assert "auth.login" in export_csv.text
        assert "dsp_" not in export_csv.text
        assert "Wrong-Password" not in export_csv.text

        export_ndjson = await admin.get(
            "/api/v1/admin/security-events/export", params={"format": "ndjson"}
        )
        assert export_ndjson.status_code == 200
        assert export_ndjson.headers["content-type"].startswith("application/x-ndjson")
        lines = [line for line in export_ndjson.text.splitlines() if line]
        assert lines and all(line.startswith("{") for line in lines)

        token_denied = await admin.get(
            "/api/v1/admin/security-events",
            headers={"Authorization": f"Bearer {raw_token}"},
        )
        assert token_denied.status_code == 403

        # A capped export keeps the NEWEST events, not the oldest.
        app.state.settings.security_export_max_rows = 1
        newest_id = await db_session.scalar(select(func.max(SecurityEvent.id)))
        capped = await admin.get("/api/v1/admin/security-events/export", params={"format": "csv"})
        assert capped.status_code == 200
        rows = capped.text.strip().splitlines()
        assert len(rows) == 2
        assert rows[1].split(",", 1)[0] == str(newest_id)

    async with real_client(app) as alice:
        await _login(alice, "alice")
        forbidden = await alice.get("/api/v1/admin/security-events")
        assert forbidden.status_code == 403

    events = await _events(db_session, "auth.login")
    assert {event.outcome for event in events} >= {"success", "failure"}
    assert all("password" not in event.detail for event in events)


async def test_password_reset_events_and_session_revocation(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    alice = await create_real_user(db_session, "alice", email="alice@example.com")

    async with real_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        requested = await client.post(
            "/api/v1/auth/password-reset/request",
            json={"username_or_email": "alice@example.com"},
            headers=csrf_headers(client),
        )
        assert requested.status_code == 202
        assert requested.json() == {"status": "accepted"}
        unknown = await client.post(
            "/api/v1/auth/password-reset/request",
            json={"username_or_email": "nobody@example.com"},
            headers=csrf_headers(client),
        )
        assert unknown.status_code == 202
        assert unknown.json() == requested.json()

    requests = await _events(db_session, "auth.password_reset_request")
    assert len(requests) == 2
    assert requests[0].detail["matched"] is True
    assert requests[1].detail["matched"] is False

    # A live session dies when the reset token is redeemed.
    live_session, _raw = await create_session(db_session, alice)
    await db_session.commit()
    from app.services.notification_preferences import issue_action_token

    token, _expires = await issue_action_token(
        db_session, user_id=alice.id, purpose="password_reset", ttl=timedelta(minutes=30)
    )
    await db_session.commit()
    async with real_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        confirmed = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": token, "new_password": "Brand-New-Password-99!"},
            headers=csrf_headers(client),
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json() == {"status": "password_updated"}

    await db_session.refresh(live_session)
    assert live_session.revoked_at is not None
    confirmations = await _events(db_session, "auth.password_reset")
    assert len(confirmations) == 1
    assert confirmations[0].user_id == alice.id
    assert confirmations[0].detail == {"sessions_revoked": True}


async def test_live_enforcement_restricts_existing_sessions_and_tokens(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    """M4/H-1: a session or token created during grace loses access after it."""
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    alice = await create_real_user(db_session, "alice")
    monkeypatch.setattr("app.api.mfa.utcnow", lambda: FIXED_NOW)
    settings = app.state.settings
    settings.mfa_enforcement = "all"
    settings.mfa_grace_days = 7

    async with real_client(app) as client:
        login = await _login(client, "alice")
        assert login.json()["mfa_setup_required"] is False
        created = await client.post(
            "/api/v1/auth/tokens",
            json={"name": "during-grace", "scopes": ["read"]},
            headers=csrf_headers(client),
        )
        assert created.status_code == 201, created.text
        raw_token = created.json()["token"]
        assert (await client.get("/api/v1/projects")).status_code == 200
        assert (
            await client.get("/api/v1/projects", headers={"Authorization": f"Bearer {raw_token}"})
        ).status_code == 200

        row = await db_session.scalar(select(UserMfa).where(UserMfa.user_id == alice.id))
        assert row is not None
        row.grace_started_at = FIXED_NOW - timedelta(days=8)
        await db_session.commit()

        blocked = await client.get("/api/v1/projects")
        assert blocked.status_code == 403, blocked.text
        assert blocked.json()["code"] == "mfa_setup_required"
        token_blocked = await client.get(
            "/api/v1/projects", headers={"Authorization": f"Bearer {raw_token}"}
        )
        assert token_blocked.status_code == 403
        assert token_blocked.json()["code"] == "mfa_setup_required"
        # Identity and MFA management stay reachable.
        assert (await client.get("/api/v1/auth/me")).status_code == 200
        assert (await client.get("/api/v1/auth/mfa")).json()["setup_required"] is True
        listed = await client.get("/api/v1/auth/sessions")
        assert listed.status_code == 200
        assert all(item["mfa_verified"] is False for item in listed.json()["items"])

        await _enroll(client)
        assert (await client.get("/api/v1/projects")).status_code == 200
        assert (
            await client.get("/api/v1/projects", headers={"Authorization": f"Bearer {raw_token}"})
        ).status_code == 200


async def test_sso_only_account_manages_mfa_with_a_code(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    monkeypatch,
) -> None:
    """M5: no password means a current TOTP/recovery code is the re-auth."""
    _wire(app, session_factory)
    monkeypatch.setattr("app.api.mfa.utcnow", lambda: FIXED_NOW)
    await seed_setup_completed(db_session)
    alice = await create_real_user(db_session, "alice")

    async with real_client(app) as client:
        await _login(client, "alice")
        _secret, codes = await _enroll(client)
        alice.password_hash = None
        await db_session.commit()

        regenerated = await client.post(
            "/api/v1/auth/mfa/recovery-codes",
            json={"code": codes[0]},
            headers=csrf_headers(client),
        )
        assert regenerated.status_code == 200, regenerated.text
        fresh = regenerated.json()["recovery_codes"]
        assert len(fresh) == 10

        disabled = await client.post(
            "/api/v1/auth/mfa/disable",
            json={"code": fresh[0]},
            headers=csrf_headers(client),
        )
        assert disabled.status_code == 204, disabled.text
        assert (await client.get("/api/v1/auth/mfa")).json()["enabled"] is False


async def test_locked_out_login_attempts_do_not_grow_the_audit_log(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    """M6: repeated blocked attempts are not audited one row per request."""
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    throttle = app.state.login_throttle
    for _ in range(5):
        throttle.record_failure("127.0.0.1")
    async with real_client(app) as client:
        response = await _login(client, "alice")
        assert response.status_code == 401
    assert await _events(db_session, "auth.login") == []


def _enable_oidc(app: FastAPI) -> None:
    settings = app.state.settings
    settings.oidc_enabled = True
    settings.oidc_issuer_url = "https://issuer.example.test"
    settings.oidc_client_id = "dispatch"
    settings.oidc_redirect_uri = "https://dispatch.example.test/api/v1/auth/oidc/callback"


async def test_oidc_state_failure_is_audited_and_coalesced(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    """M7/MN-1: a real failure is audited once per source window."""
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    _enable_oidc(app)

    async with real_client(app) as client:
        for _ in range(3):
            response = await client.get(
                "/api/v1/auth/oidc/callback",
                params={"code": "abc", "state": "forged"},
                headers={"Cookie": "dispatch_oidc_state=bogus"},
            )
            assert response.status_code == 400, response.text
            assert response.json()["code"] == "oidc_state_invalid"

    events = await _events(db_session, "auth.oidc_login")
    assert len(events) == 1
    assert events[0].outcome == "denied"
    assert events[0].detail == {"reason": "state_invalid"}


async def test_oidc_anonymous_failures_do_not_grow_the_audit_log(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    """MN-1: no state context and repeated hits must not write rows."""
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    _enable_oidc(app)

    async with real_client(app) as client:
        for _ in range(5):
            assert (
                await client.get("/api/v1/auth/oidc/callback", params={"error": "access_denied"})
            ).status_code == 400
            assert (
                await client.get("/api/v1/auth/oidc/callback", params={"code": "x", "state": "y"})
            ).status_code == 400

    assert await _events(db_session, "auth.oidc_login") == []


async def test_enforcement_never_locks_out_when_the_settings_key_disappears(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    """L5/M-3: unusable key means no restriction (enrollment is impossible)."""
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    settings = app.state.settings
    settings.mfa_enforcement = "all"
    settings.mfa_grace_days = 0

    async with real_client(app) as client:
        login = await _login(client, "alice")
        assert login.status_code == 200
        assert login.json()["mfa_setup_required"] is True
        assert (await client.get("/api/v1/projects")).status_code == 403
        settings.settings_key = SecretStr("")
        assert (await client.get("/api/v1/projects")).status_code == 200
