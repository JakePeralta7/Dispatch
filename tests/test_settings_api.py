"""Admin settings API: auth/CSRF/token, secrets, validation, OIDC live config."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import CurrentUser, get_current_user
from app.auth.tokens import hash_token
from app.config import Settings
from app.db import get_session
from app.errors import AppError
from app.main import create_app
from app.models import ApiToken, User
from app.services.settings import update_settings as service_update_settings
from app.services.settings_crypto import decrypt_secret
from app.services.settings_registry import FIELD_BY_KEY
from app.services.settings_store import get_secret_row, list_secret_rows
from tests.api_helpers import error_fields
from tests.auth_helpers import create_real_user, seed_setup_completed
from tests.conftest import _test_database_url

SETTINGS_KEY = SecretStr("api-test-settings-key-" + "k" * 32)
SECRET_VALUE = "api-test-oidc-secret-value-123"


@pytest.fixture
def app() -> FastAPI:
    """Module-local app with the bootstrap settings encryption key set."""
    return create_app(Settings(database_url=_test_database_url(), settings_key=SETTINGS_KEY))


@asynccontextmanager
async def _client_for_app(
    application: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    user: User,
) -> AsyncIterator[httpx.AsyncClient]:
    """Authenticated test client with CSRF for an arbitrary app instance."""

    async def _current_user() -> CurrentUser:
        return CurrentUser(user=user)

    async def _session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    application.dependency_overrides[get_current_user] = _current_user
    application.dependency_overrides[get_session] = _session
    holder: dict[str, httpx.AsyncClient] = {}

    async def _add_csrf(request: httpx.Request) -> None:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            token = holder["client"].cookies.get("dispatch_csrf")
            if token and "x-csrf-token" not in request.headers:
                request.headers["X-CSRF-Token"] = token

    transport = httpx.ASGITransport(app=application)
    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            event_hooks={"request": [_add_csrf]},
        ) as client:
            holder["client"] = client
            await client.get("/api/v1/auth/csrf")
            yield client
    finally:
        application.dependency_overrides.pop(get_current_user, None)
        application.dependency_overrides.pop(get_session, None)


async def _users(db: AsyncSession) -> tuple[User, User]:
    admin = await create_real_user(db, "settings-admin", is_instance_admin=True)
    member = await create_real_user(db, "settings-member", is_instance_admin=False)
    return admin, member


def _fields(body: dict[str, object]) -> dict[str, dict[str, object]]:
    sections = body["sections"]
    assert isinstance(sections, list)
    result: dict[str, dict[str, object]] = {}
    for section in sections:
        assert isinstance(section, dict)
        assert section["title"] and section["description"]
        for field in section["fields"]:
            assert isinstance(field, dict)
            result[str(field["key"])] = field
    return result


# --- metadata / auth / CSRF ----------------------------------------------------


async def test_get_settings_metadata_values_and_admin_only(
    authed_client, db_session: AsyncSession
) -> None:
    admin, member = await _users(db_session)
    async with authed_client(admin) as client:
        response = await client.get("/api/v1/settings")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["revision"] == 0
        fields = _fields(body)
        assert set(fields) == {
            "log_level",
            "enable_docs",
            "oidc_enabled",
            "oidc_issuer_url",
            "oidc_client_id",
            "oidc_client_secret",
            "oidc_redirect_uri",
            "trusted_proxies",
            "cookie_secure",
            "attachment_max_bytes",
            "custom_fields_per_project_limit",
            "retention_enabled",
            "retention_activity_days",
            "retention_interval_seconds",
            "retention_batch_size",
            "retention_max_per_run",
            "scheduler_enabled",
            "scheduler_interval_seconds",
            "scheduler_batch_size",
            "scheduler_max_attempts",
            "reminder_due_soon_minutes",
            "reminder_overdue_enabled",
            "reminder_timezone",
            "retention_webhook_delivery_days",
            "retention_webhook_delivery_max_per_subscription",
            "mfa_enforcement",
            "mfa_grace_days",
            "mfa_issuer",
            "security_retention_days",
            "security_export_max_rows",
            "email_enabled",
            "smtp_host",
            "smtp_port",
            "smtp_security",
            "smtp_username",
            "smtp_password",
            "smtp_from_address",
            "smtp_from_name",
            "smtp_timeout_seconds",
            "public_base_url",
            "web_push_enabled",
            "web_push_vapid_public_key",
            "web_push_vapid_private_key",
            "web_push_subject",
            "web_push_ttl_seconds",
            "web_push_timeout_seconds",
        }
        for field in fields.values():
            for key in (
                "key",
                "label",
                "description",
                "type",
                "options",
                "min",
                "max",
                "restart_required",
                "secret",
                "configured",
            ):
                assert key in field, (field.get("key"), key)
        secret_field = fields["oidc_client_secret"]
        assert secret_field["secret"] is True
        assert secret_field["configured"] is False
        assert "default" in secret_field and secret_field["default"] == ""
        assert fields["log_level"]["options"] == ["debug", "info", "warning", "error", "critical"]
        assert fields["attachment_max_bytes"]["min"] == 1
        assert fields["retention_activity_days"]["min"] == 0

        for restart_key in (
            "enable_docs",
            "log_level",
            "retention_enabled",
            "retention_activity_days",
            "retention_interval_seconds",
            "retention_batch_size",
            "retention_max_per_run",
            "scheduler_enabled",
            "scheduler_interval_seconds",
            "scheduler_batch_size",
            "scheduler_max_attempts",
            "reminder_due_soon_minutes",
            "reminder_overdue_enabled",
            "reminder_timezone",
            "retention_webhook_delivery_days",
            "retention_webhook_delivery_max_per_subscription",
            "security_retention_days",
        ):
            assert fields[restart_key]["restart_required"] is True, restart_key
        for live_key in (
            "oidc_enabled",
            "oidc_issuer_url",
            "oidc_client_id",
            "oidc_client_secret",
            "oidc_redirect_uri",
            "trusted_proxies",
            "cookie_secure",
            "attachment_max_bytes",
            "mfa_enforcement",
            "mfa_grace_days",
            "mfa_issuer",
            "security_export_max_rows",
        ):
            assert fields[live_key]["restart_required"] is False, live_key

        values = body["values"]
        assert "oidc_client_secret" not in values
        assert values["oidc_client_secret_configured"] is False
        assert values["log_level"] == "info"
        assert values["trusted_proxies"] == []
        assert values["attachment_max_bytes"] == 25 * 1024 * 1024

    async with authed_client(member) as client:
        denied_get = await client.get("/api/v1/settings")
        assert denied_get.status_code == 403, denied_get.text
        assert denied_get.json()["code"] == "forbidden"
        denied_put = await client.put(
            "/api/v1/settings",
            json={"expected_revision": 0, "values": {"log_level": "debug"}},
        )
        assert denied_put.status_code == 403, denied_put.text
        assert denied_put.json()["code"] == "forbidden"


async def test_settings_requires_authentication(
    client: httpx.AsyncClient,
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    await seed_setup_completed(db_session)
    response = await client.get("/api/v1/settings")
    assert response.status_code == 401, response.text
    assert response.json()["code"] == "unauthorized"


async def test_settings_put_requires_valid_csrf_for_session_cookies(
    authed_client, db_session: AsyncSession
) -> None:
    admin, _member = await _users(db_session)
    async with authed_client(admin) as client:
        rejected = await client.put(
            "/api/v1/settings",
            json={"expected_revision": 0, "values": {"log_level": "debug"}},
            headers={"X-CSRF-Token": "bogus-token"},
        )
        assert rejected.status_code == 403, rejected.text
        assert rejected.json()["code"] == "csrf_invalid"
        unchanged = await client.get("/api/v1/settings")
        assert unchanged.json()["revision"] == 0
        assert unchanged.json()["values"]["log_level"] == "info"


async def test_api_tokens_cannot_access_settings_even_for_admin(
    client: httpx.AsyncClient,
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    admin, _member = await _users(db_session)
    await seed_setup_completed(db_session)
    plaintext = "dsp-settings-token-00000000000000000"
    db_session.add(
        ApiToken(
            user_id=admin.id,
            name="admin token",
            token_hash=hash_token(plaintext),
            scopes=["read", "write"],
        )
    )
    await db_session.commit()
    headers = {"Authorization": f"Bearer {plaintext}"}
    read = await client.get("/api/v1/settings", headers=headers)
    assert read.status_code == 403, read.text
    assert read.json()["code"] == "scope_forbidden"
    write = await client.put(
        "/api/v1/settings",
        json={"expected_revision": 0, "values": {"log_level": "debug"}},
        headers=headers,
    )
    assert write.status_code == 403, write.text
    assert write.json()["code"] == "scope_forbidden"


# --- PUT semantics / revisions / validation ------------------------------------


async def test_put_revision_conflict_restart_flags_and_live_refresh(
    app: FastAPI, authed_client, db_session: AsyncSession
) -> None:
    admin, _member = await _users(db_session)
    async with authed_client(admin) as client:
        saved = await client.put(
            "/api/v1/settings",
            json={
                "expected_revision": 0,
                "values": {
                    "log_level": "debug",
                    "cookie_secure": True,
                    "trusted_proxies": ["10.0.0.0/8"],
                    "attachment_max_bytes": 4096,
                    "enable_docs": True,
                    "retention_enabled": False,
                },
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["revision"] == 1
        assert body["restart_required"] == ["enable_docs", "log_level", "retention_enabled"]
        assert body["values"]["log_level"] == "debug"
        assert body["values"]["cookie_secure"] is True
        assert body["values"]["trusted_proxies"] == ["10.0.0.0/8"]
        assert body["values"]["attachment_max_bytes"] == 4096
        assert body["values"]["enable_docs"] is True
        assert body["values"]["retention_enabled"] is False
        # Request-scoped fields are live on the app snapshot after PUT.
        assert app.state.settings.cookie_secure is True
        assert app.state.settings.trusted_proxies == ["10.0.0.0/8"]
        assert app.state.settings.attachment_max_bytes == 4096

        stale = await client.put(
            "/api/v1/settings",
            json={"expected_revision": 0, "values": {"log_level": "error"}},
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "settings_conflict"

        via_header = await client.put(
            "/api/v1/settings",
            json={"values": {"log_level": "warning"}},
            headers={"If-Match": '"1"'},
        )
        assert via_header.status_code == 200, via_header.text
        assert via_header.json()["revision"] == 2
        assert via_header.json()["values"]["log_level"] == "warning"
        assert app.state.settings.log_level == "warning"

        missing_revision = await client.put(
            "/api/v1/settings", json={"values": {"log_level": "error"}}
        )
        assert missing_revision.status_code == 422, missing_revision.text
        assert "expected_revision" in error_fields(missing_revision.json())


async def test_put_validation_is_field_keyed_and_all_or_nothing(
    authed_client, db_session: AsyncSession
) -> None:
    admin, _member = await _users(db_session)
    async with authed_client(admin) as client:
        bad = await client.put(
            "/api/v1/settings",
            json={
                "expected_revision": 0,
                "values": {
                    "log_level": "error",
                    "attachment_max_bytes": 0,
                    "oidc_issuer_url": "not-a-url",
                    "retention_interval_seconds": "many",
                    "trusted_proxies": "127.0.0.1",
                    "oidc_client_secret": 987,
                    "unknown_setting": True,
                    "database_url": "postgresql://elsewhere",
                    "oidc_client_secret_configured": True,
                },
            },
        )
        assert bad.status_code == 422, bad.text
        error = bad.json()
        assert error["code"] == "validation_error"
        assert {
            "attachment_max_bytes",
            "oidc_issuer_url",
            "retention_interval_seconds",
            "trusted_proxies",
            "oidc_client_secret",
            "unknown_setting",
            "database_url",
            "oidc_client_secret_configured",
        } <= error_fields(error)
        current = await client.get("/api/v1/settings")
        assert current.json()["revision"] == 0
        assert current.json()["values"]["log_level"] == "info"


# --- secrets write-only / encrypted / key missing ------------------------------


async def test_secrets_write_only_set_keep_replace_clear_no_leak(
    app: FastAPI,
    authed_client,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    admin, _member = await _users(db_session)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        async with authed_client(admin) as client:
            saved = await client.put(
                "/api/v1/settings",
                json={
                    "expected_revision": 0,
                    "values": {"oidc_client_secret": SECRET_VALUE},
                },
            )
            assert saved.status_code == 200, saved.text
            assert SECRET_VALUE not in saved.text
            body = saved.json()
            assert body["revision"] == 1
            assert body["values"]["oidc_client_secret_configured"] is True
            assert "oidc_client_secret" not in body["values"]
            assert _fields(body)["oidc_client_secret"]["configured"] is True
            assert app.state.settings.oidc_client_secret.get_secret_value() == SECRET_VALUE

            fetched = await client.get("/api/v1/settings")
            assert SECRET_VALUE not in fetched.text
            assert fetched.json()["values"]["oidc_client_secret_configured"] is True
            assert "oidc_client_secret" not in fetched.json()["values"]

            # Blank keeps the existing secret.
            kept = await client.put(
                "/api/v1/settings",
                json={
                    "expected_revision": 1,
                    "values": {"oidc_client_secret": ""},
                },
            )
            assert kept.status_code == 200, kept.text
            assert kept.json()["revision"] == 2
            assert kept.json()["values"]["oidc_client_secret_configured"] is True
            row = await get_secret_row(db_session, "oidc_client_secret")
            assert row is not None
            assert SECRET_VALUE not in row.ciphertext
            assert decrypt_secret(row.ciphertext, SETTINGS_KEY) == SECRET_VALUE

            # Omitted secret on an unrelated update also keeps it.
            other = await client.put(
                "/api/v1/settings",
                json={"expected_revision": 2, "values": {"log_level": "debug"}},
            )
            assert other.status_code == 200, other.text
            assert other.json()["revision"] == 3
            assert other.json()["values"]["oidc_client_secret_configured"] is True

            # Non-empty replaces.
            replaced = await client.put(
                "/api/v1/settings",
                json={
                    "expected_revision": 3,
                    "values": {"oidc_client_secret": "replacement-secret-value"},
                },
            )
            assert replaced.status_code == 200, replaced.text
            assert "replacement-secret-value" not in replaced.text
            assert replaced.json()["revision"] == 4
            replaced_row = await get_secret_row(db_session, "oidc_client_secret")
            assert replaced_row is not None
            assert (
                decrypt_secret(replaced_row.ciphertext, SETTINGS_KEY) == "replacement-secret-value"
            )

            # Explicit null clears.
            cleared = await client.put(
                "/api/v1/settings",
                json={"expected_revision": 4, "values": {"oidc_client_secret": None}},
            )
            assert cleared.status_code == 200, cleared.text
            assert cleared.json()["revision"] == 5
            assert cleared.json()["values"]["oidc_client_secret_configured"] is False
            assert _fields(cleared.json())["oidc_client_secret"]["configured"] is False
            assert await get_secret_row(db_session, "oidc_client_secret") is None
            assert await list_secret_rows(db_session) == {}

    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert SECRET_VALUE not in logs
    assert "replacement-secret-value" not in logs
    assert SETTINGS_KEY.get_secret_value() not in logs


async def test_settings_work_without_key_but_secret_save_is_coded(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    admin, _member = await _users(db_session)
    await seed_setup_completed(db_session)
    no_key_app = create_app(Settings(database_url=_test_database_url()))
    async with _client_for_app(no_key_app, session_factory, admin) as client:
        get_response = await client.get("/api/v1/settings")
        assert get_response.status_code == 200, get_response.text
        nonsecret = await client.put(
            "/api/v1/settings",
            json={"expected_revision": 0, "values": {"log_level": "debug"}},
        )
        assert nonsecret.status_code == 200, nonsecret.text
        secret_attempt = await client.put(
            "/api/v1/settings",
            json={
                "expected_revision": 1,
                "values": {"oidc_client_secret": "cannot-store-without-key"},
            },
        )
        assert secret_attempt.status_code == 503, secret_attempt.text
        body = secret_attempt.json()
        assert body["code"] == "settings_key_missing"
        assert "oidc_client_secret" in error_fields(body)
        assert "cannot-store-without-key" not in secret_attempt.text
        after = await client.get("/api/v1/settings")
        assert after.json()["revision"] == 1
        assert after.json()["values"]["oidc_client_secret_configured"] is False


async def test_secret_clear_without_key_is_allowed_but_set_is_coded(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    admin, _member = await _users(db_session)
    await seed_setup_completed(db_session)
    async with session_factory() as db:
        await service_update_settings(
            db,
            expected_revision=0,
            raw_values={"oidc_client_secret": "pre-existing-secret"},
            actor_user_id=None,
            settings_key=SETTINGS_KEY,
        )
    no_key_app = create_app(Settings(database_url=_test_database_url()))
    async with _client_for_app(no_key_app, session_factory, admin) as client:
        before = await client.get("/api/v1/settings")
        assert before.status_code == 200, before.text
        assert before.json()["revision"] == 1
        assert before.json()["values"]["oidc_client_secret_configured"] is True

        replaced = await client.put(
            "/api/v1/settings",
            json={
                "expected_revision": 1,
                "values": {"oidc_client_secret": "cannot-set-without-key"},
            },
        )
        assert replaced.status_code == 503, replaced.text
        assert replaced.json()["code"] == "settings_key_missing"

        cleared = await client.put(
            "/api/v1/settings",
            json={"expected_revision": 1, "values": {"oidc_client_secret": None}},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["revision"] == 2
        assert cleared.json()["values"]["oidc_client_secret_configured"] is False
        assert await get_secret_row(db_session, "oidc_client_secret") is None


# --- OIDC stored config behavior / fail-closed ---------------------------------


async def test_oidc_stored_config_is_live_and_fail_closed(
    app: FastAPI,
    authed_client,
    override_get_session: None,
    db_session: AsyncSession,
) -> None:
    admin, _member = await _users(db_session)
    await seed_setup_completed(db_session)
    async with authed_client(admin) as client:
        enabled = await client.put(
            "/api/v1/settings",
            json={
                "expected_revision": 0,
                "values": {
                    "oidc_enabled": True,
                    "oidc_issuer_url": "https://issuer.example.test",
                    "oidc_client_id": "dispatch-web",
                    "oidc_client_secret": SECRET_VALUE,
                    "oidc_redirect_uri": "https://app.example.test/api/v1/auth/oidc/callback",
                },
            },
        )
        assert enabled.status_code == 200, enabled.text
        assert SECRET_VALUE not in enabled.text
        assert app.state.settings.oidc_configured is True
        assert app.state.settings.oidc_client_secret.get_secret_value() == SECRET_VALUE

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as public:
        probe = await public.get("/api/v1/auth/oidc/config")
        assert probe.status_code == 200
        assert probe.json() == {"enabled": True}

    # Incomplete enabled config stays fail-closed: endpoints answer 404.
    async with authed_client(admin) as client:
        cleared = await client.put(
            "/api/v1/settings",
            json={
                "expected_revision": 1,
                "values": {
                    "oidc_client_id": "",
                    "oidc_client_secret": None,
                },
            },
        )
        assert cleared.status_code == 200, cleared.text
        assert app.state.settings.oidc_configured is False
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as public:
        probe = await public.get("/api/v1/auth/oidc/config")
        assert probe.json() == {"enabled": False}
        login = await public.get("/api/v1/auth/oidc/login")
        assert login.status_code == 404, login.text
        assert login.json()["code"] == "oidc_not_configured"


async def test_mfa_enforcement_requires_a_settings_key(db_session: AsyncSession) -> None:
    """M3: enabling enforcement without the key is rejected upfront."""
    admin, _member = await _users(db_session)
    with pytest.raises(AppError) as rejected:
        await service_update_settings(
            db_session,
            expected_revision=0,
            raw_values={"mfa_enforcement": "all"},
            actor_user_id=admin.id,
            settings_key=None,
        )
    assert rejected.value.code == "validation_error"
    assert rejected.value.fields is not None
    assert "mfa_enforcement" in rejected.value.fields

    saved = await service_update_settings(
        db_session,
        expected_revision=0,
        raw_values={"mfa_enforcement": "all"},
        actor_user_id=admin.id,
        settings_key=SETTINGS_KEY,
    )
    assert saved.snapshot.values["mfa_enforcement"] == "all"


# --- additive UI group metadata -----------------------------------------------


async def test_get_settings_exposes_complete_group_metadata(
    authed_client, db_session: AsyncSession
) -> None:
    admin, _member = await _users(db_session)
    async with authed_client(admin) as client:
        response = await client.get("/api/v1/settings")
        assert response.status_code == 200, response.text
    body = response.json()
    sections = {section["id"]: section for section in body["sections"]}
    assert set(sections) == {
        "general",
        "oidc",
        "network",
        "attachments",
        "custom_fields",
        "retention",
        "scheduler",
        "security",
        "email",
        "push",
    }
    for section in sections.values():
        assert section["groups"], section["id"]
        group_ids = [group["id"] for group in section["groups"]]
        assert len(group_ids) == len(set(group_ids))
        by_id = {group["id"]: group for group in section["groups"]}
        for group in section["groups"]:
            assert group["title"] and group["description"]
            assert group["anchor"] == f"settings-{section['id']}-{group['id']}"
            assert isinstance(group["advanced"], bool)
        for field in section["fields"]:
            assert field["group"] in by_id, field["key"]
            assert field["advanced"] is by_id[field["group"]]["advanced"]
            if field["advanced"]:
                assert field["secret"] is False
        assert len(section["fields"]) == sum(
            1 for field in section["fields"] if field["group"] in by_id
        )
    provider = next(group for group in sections["oidc"]["groups"] if group["id"] == "provider")
    assert provider["visible_when"] == {"oidc_enabled": "true"}
    assert provider["note"]
    secret_group = next(
        group for group in sections["oidc"]["groups"] if group["id"] == "client-secret"
    )
    assert secret_group["advanced"] is False
    # Groups are additive: the flat field list every old client reads is intact.
    assert len(_fields(body)) == len(FIELD_BY_KEY)
