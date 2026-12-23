"""Runtime settings store, crypto, effective overlay, and legacy import."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.errors import AppError
from app.main import create_app
from app.models import AppSettings, User
from app.services.settings import (
    _merge_stored_values,
    apply_runtime_values,
    get_settings_snapshot,
    import_legacy_env_once,
    load_effective_settings,
    run_legacy_env_import,
    startup_load_settings,
    update_settings,
)
from app.services.settings_crypto import (
    SettingsCryptoError,
    SettingsKeyMissingError,
    SettingsSecretDecryptError,
    decrypt_secret,
    derive_fernet_key,
    encrypt_secret,
)
from app.services.settings_store import get_secret_row, list_secret_rows
from tests.conftest import _test_database_url

SETTINGS_KEY = SecretStr("test-settings-key-" + "s" * 32)


def _base(**overrides: Any) -> Settings:
    return Settings(database_url=_test_database_url(), **overrides)


# --- crypto --------------------------------------------------------------------


def test_crypto_roundtrip_and_derived_fernet_key() -> None:
    token = encrypt_secret("top-secret-value", SETTINGS_KEY)
    assert "top-secret-value" not in token
    assert decrypt_secret(token, SETTINGS_KEY) == "top-secret-value"
    assert derive_fernet_key(SETTINGS_KEY) == derive_fernet_key(SETTINGS_KEY)
    assert derive_fernet_key(SETTINGS_KEY) is not None
    assert len(derive_fernet_key(SETTINGS_KEY) or b"") == 44
    assert SETTINGS_KEY.get_secret_value() not in token


def test_crypto_missing_key_and_wrong_key_fail_coded() -> None:
    token = encrypt_secret("plain", SETTINGS_KEY)
    assert derive_fernet_key(SecretStr("")) is None
    assert derive_fernet_key(None) is None
    with pytest.raises(SettingsKeyMissingError):
        encrypt_secret("plain", None)
    with pytest.raises(SettingsKeyMissingError):
        decrypt_secret(token, SecretStr(""))
    with pytest.raises(SettingsSecretDecryptError):
        decrypt_secret(token, SecretStr("wrong-" + "w" * 40))
    with pytest.raises(SettingsCryptoError):
        derive_fernet_key("too-short")
    with pytest.raises(SettingsCryptoError):
        decrypt_secret("not-a-fernet-token", SETTINGS_KEY)


# --- model constraints ---------------------------------------------------------


async def test_app_settings_singleton_and_secret_constraints(db_engine: AsyncEngine) -> None:
    async with db_engine.begin() as conn:
        default = (
            await conn.execute(
                text("INSERT INTO app_settings (id) VALUES (1) RETURNING revision, values")
            )
        ).one()
        assert default[0] == 0
        assert default[1] == {}
        with pytest.raises(IntegrityError):
            async with conn.begin_nested():
                await conn.execute(text("INSERT INTO app_settings (id) VALUES (2)"))
        with pytest.raises(IntegrityError):
            async with conn.begin_nested():
                await conn.execute(
                    text("INSERT INTO app_setting_secret (key, ciphertext) VALUES ('k', '')")
                )


async def test_settings_actor_fk_sets_null_on_user_delete(
    db_session: AsyncSession,
) -> None:
    user = User(
        username="settings-actor",
        display_name="Actor",
        password_hash="x",
        is_instance_admin=True,
    )
    db_session.add(user)
    await db_session.commit()
    await update_settings(
        db_session,
        expected_revision=0,
        raw_values={"log_level": "debug"},
        actor_user_id=user.id,
        settings_key=SETTINGS_KEY,
    )
    row = await db_session.scalar(select(AppSettings))
    assert row is not None and row.updated_by_user_id == user.id
    await db_session.execute(delete(User).where(User.id == user.id))
    await db_session.commit()
    refreshed = await db_session.scalar(
        select(AppSettings).execution_options(populate_existing=True)
    )
    assert refreshed is not None and refreshed.updated_by_user_id is None


# --- store/service -------------------------------------------------------------


async def test_defaults_and_snapshot_shape(db_session: AsyncSession) -> None:
    snapshot = await get_settings_snapshot(db_session)
    assert snapshot.revision == 0
    assert snapshot.values["log_level"] == "info"
    assert snapshot.values["enable_docs"] is False
    assert snapshot.values["trusted_proxies"] == []
    assert snapshot.values["attachment_max_bytes"] == 25 * 1024 * 1024
    assert snapshot.values["retention_enabled"] is True
    assert snapshot.secret_configured == {
        "oidc_client_secret": False,
        "smtp_password": False,
        "web_push_vapid_private_key": False,
    }
    assert "oidc_client_secret" not in snapshot.values


async def test_update_revision_validation_and_all_or_nothing(
    db_session: AsyncSession,
) -> None:
    result = await update_settings(
        db_session,
        expected_revision=0,
        raw_values={"log_level": "DEBUG", "trusted_proxies": ["127.0.0.1", " 10.0.0.0/8 "]},
        actor_user_id=None,
        settings_key=SETTINGS_KEY,
    )
    assert result.revision == 1
    assert result.snapshot.values["log_level"] == "debug"
    assert result.snapshot.values["trusted_proxies"] == ["127.0.0.1", "10.0.0.0/8"]
    assert result.restart_required == ["log_level"]

    stale = await get_settings_snapshot(db_session)
    assert stale.revision == 1
    with pytest.raises(AppError) as excinfo:
        await update_settings(
            db_session,
            expected_revision=0,
            raw_values={"log_level": "error"},
            actor_user_id=None,
            settings_key=SETTINGS_KEY,
        )
    assert excinfo.value.status == 409
    assert excinfo.value.code == "settings_conflict"

    with pytest.raises(AppError) as excinfo:
        await update_settings(
            db_session,
            expected_revision=1,
            raw_values={
                "log_level": "warning",
                "attachment_max_bytes": 0,
                "oidc_issuer_url": "not-a-url",
                "trusted_proxies": "not-a-list",
                "unknown_key": True,
                "database_url": "postgresql://evil",
                "oidc_client_secret_configured": True,
            },
            actor_user_id=None,
            settings_key=SETTINGS_KEY,
        )
    error = excinfo.value
    assert error.status == 422
    assert error.code == "validation_error"
    assert error.fields is not None
    assert {
        "attachment_max_bytes",
        "oidc_issuer_url",
        "trusted_proxies",
        "unknown_key",
        "database_url",
        "oidc_client_secret_configured",
    } <= set(error.fields)
    # All-or-nothing: the valid log_level change was not applied.
    unchanged = await get_settings_snapshot(db_session)
    assert unchanged.revision == 1
    assert unchanged.values["log_level"] == "debug"
    assert unchanged.values["attachment_max_bytes"] == 25 * 1024 * 1024


async def test_secret_set_keep_clear_and_ciphertext_at_rest(
    db_session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        set_result = await update_settings(
            db_session,
            expected_revision=0,
            raw_values={"oidc_client_secret": "very-secret-value-1"},
            actor_user_id=None,
            settings_key=SETTINGS_KEY,
        )
    assert set_result.revision == 1
    assert set_result.snapshot.secret_configured == {
        "oidc_client_secret": True,
        "smtp_password": False,
        "web_push_vapid_private_key": False,
    }
    assert "very-secret-value-1" not in repr(set_result)
    assert "very-secret-value-1" not in "\n".join(r.getMessage() for r in caplog.records)

    row = await get_secret_row(db_session, "oidc_client_secret")
    assert row is not None
    assert row.ciphertext != "very-secret-value-1"
    assert "very-secret-value-1" not in row.ciphertext
    assert decrypt_secret(row.ciphertext, SETTINGS_KEY) == "very-secret-value-1"

    # Blank string keeps the stored secret (write-only field convention).
    keep_blank = await update_settings(
        db_session,
        expected_revision=1,
        raw_values={"oidc_client_secret": ""},
        actor_user_id=None,
        settings_key=SETTINGS_KEY,
    )
    assert keep_blank.revision == 2
    assert keep_blank.snapshot.secret_configured == {
        "oidc_client_secret": True,
        "smtp_password": False,
        "web_push_vapid_private_key": False,
    }
    kept = await get_secret_row(db_session, "oidc_client_secret")
    assert kept is not None
    assert decrypt_secret(kept.ciphertext, SETTINGS_KEY) == "very-secret-value-1"

    # Omitted field on an unrelated update also keeps the secret.
    other = await update_settings(
        db_session,
        expected_revision=2,
        raw_values={"log_level": "warning"},
        actor_user_id=None,
        settings_key=SETTINGS_KEY,
    )
    assert other.revision == 3
    assert other.snapshot.secret_configured == {
        "oidc_client_secret": True,
        "smtp_password": False,
        "web_push_vapid_private_key": False,
    }
    assert (await list_secret_rows(db_session))["oidc_client_secret"] == kept.ciphertext

    # Non-empty replaces.
    replaced = await update_settings(
        db_session,
        expected_revision=3,
        raw_values={"oidc_client_secret": "very-secret-value-2"},
        actor_user_id=None,
        settings_key=SETTINGS_KEY,
    )
    assert replaced.revision == 4
    replaced_row = await get_secret_row(db_session, "oidc_client_secret")
    assert replaced_row is not None
    assert decrypt_secret(replaced_row.ciphertext, SETTINGS_KEY) == "very-secret-value-2"

    # Explicit null clears.
    cleared = await update_settings(
        db_session,
        expected_revision=4,
        raw_values={"oidc_client_secret": None},
        actor_user_id=None,
        settings_key=SETTINGS_KEY,
    )
    assert cleared.revision == 5
    assert cleared.snapshot.secret_configured == {
        "oidc_client_secret": False,
        "smtp_password": False,
        "web_push_vapid_private_key": False,
    }
    assert await get_secret_row(db_session, "oidc_client_secret") is None


async def test_secret_write_requires_settings_key_and_rejects_non_string(
    db_session: AsyncSession,
) -> None:
    with pytest.raises(AppError) as excinfo:
        await update_settings(
            db_session,
            expected_revision=0,
            raw_values={"oidc_client_secret": "secret"},
            actor_user_id=None,
            settings_key=SecretStr(""),
        )
    assert excinfo.value.status == 503
    assert excinfo.value.code == "settings_key_missing"
    assert excinfo.value.fields is not None
    assert "oidc_client_secret" in excinfo.value.fields

    with pytest.raises(AppError) as excinfo:
        await update_settings(
            db_session,
            expected_revision=0,
            raw_values={"oidc_client_secret": 12345},
            actor_user_id=None,
            settings_key=SETTINGS_KEY,
        )
    assert excinfo.value.status == 422
    assert excinfo.value.fields is not None
    assert "oidc_client_secret" in excinfo.value.fields

    # Non-secret PUT works without a key.
    ok = await update_settings(
        db_session,
        expected_revision=0,
        raw_values={"log_level": "debug"},
        actor_user_id=None,
        settings_key=SecretStr(""),
    )
    assert ok.revision == 1

    # Explicit null clear works even when the encryption key is unavailable:
    # deleting ciphertext needs no decryption.
    await update_settings(
        db_session,
        expected_revision=1,
        raw_values={"oidc_client_secret": "stored-with-key"},
        actor_user_id=None,
        settings_key=SETTINGS_KEY,
    )
    cleared = await update_settings(
        db_session,
        expected_revision=2,
        raw_values={"oidc_client_secret": None},
        actor_user_id=None,
        settings_key=SecretStr(""),
    )
    assert cleared.revision == 3
    assert cleared.snapshot.secret_configured == {
        "oidc_client_secret": False,
        "smtp_password": False,
        "web_push_vapid_private_key": False,
    }
    assert await get_secret_row(db_session, "oidc_client_secret") is None


async def test_load_effective_settings_overlay_and_fail_closed_on_missing_key(
    db_session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    await update_settings(
        db_session,
        expected_revision=0,
        raw_values={
            "oidc_enabled": True,
            "oidc_issuer_url": "https://issuer.example.test/",
            "oidc_client_id": "dispatch-web",
            "oidc_client_secret": "stored-oidc-secret",
            "oidc_redirect_uri": "https://app.example.test/api/v1/auth/oidc/callback",
            "cookie_secure": True,
            "trusted_proxies": ["10.0.0.0/8"],
            "attachment_max_bytes": 1234,
            "enable_docs": True,
            "retention_enabled": False,
        },
        actor_user_id=None,
        settings_key=SETTINGS_KEY,
    )
    base = _base(settings_key=SETTINGS_KEY)
    effective = await load_effective_settings(db_session, base)
    assert effective.oidc_configured is True
    assert effective.oidc_issuer_url == "https://issuer.example.test"
    assert effective.oidc_client_secret.get_secret_value() == "stored-oidc-secret"
    assert effective.cookie_secure is True
    assert effective.trusted_proxies == ["10.0.0.0/8"]
    assert effective.attachment_max_bytes == 1234
    assert effective.enable_docs is True
    assert effective.retention_enabled is False
    # Bootstrap-only fields are preserved from the base Settings.
    assert effective.database_url == base.database_url

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        no_key = await load_effective_settings(db_session, _base(settings_key=SecretStr("")))
    assert no_key.oidc_client_secret.get_secret_value() == ""
    assert no_key.oidc_enabled is False
    assert no_key.oidc_configured is False
    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert "oidc_client_secret" in messages
    assert "SettingsKeyMissingError" in messages
    assert "stored-oidc-secret" not in messages

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        wrong_key = await load_effective_settings(
            db_session, _base(settings_key=SecretStr("wrong-key-" + "w" * 32))
        )
    assert wrong_key.oidc_client_secret.get_secret_value() == ""
    assert wrong_key.oidc_enabled is False
    assert wrong_key.oidc_configured is False
    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert "SettingsSecretDecryptError" in messages
    assert "stored-oidc-secret" not in messages


async def test_apply_runtime_values_helper() -> None:
    base = _base(settings_key=SETTINGS_KEY)
    effective = apply_runtime_values(
        base,
        {"log_level": "ERROR", "trusted_proxies": ["192.0.2.1"]},
        {"oidc_client_secret": "abc"},
    )
    assert effective.log_level == "error"
    assert effective.trusted_proxies == ["192.0.2.1"]
    assert effective.oidc_client_secret.get_secret_value() == "abc"
    assert _merge_stored_values({"bad": 1})["log_level"] == "info"


# --- one-time legacy env import ------------------------------------------------


async def test_legacy_env_import_once_encrypts_and_logs_names_only(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("DISPATCH_OIDC_ENABLED", "true")
    monkeypatch.setenv("DISPATCH_OIDC_ISSUER_URL", "https://issuer.example.test/")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_ID", "dispatch-web")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "legacy-secret-value")
    monkeypatch.setenv("DISPATCH_OIDC_REDIRECT_URI", "https://app.example.test/cb")
    monkeypatch.setenv("DISPATCH_ATTACHMENT_MAX_BYTES", "4096")
    monkeypatch.setenv("DISPATCH_RETENTION_ENABLED", "false")
    monkeypatch.setenv("DISPATCH_TRUSTED_PROXIES", "127.0.0.1,10.0.0.0/8")

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        imported = await run_legacy_env_import(session_factory, SETTINGS_KEY)
    assert imported is True
    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert "DISPATCH_OIDC_CLIENT_SECRET" in messages
    assert "DISPATCH_ATTACHMENT_MAX_BYTES" in messages
    assert "legacy-secret-value" not in messages

    async with session_factory() as db:
        snapshot = await get_settings_snapshot(db)
        assert snapshot.revision == 1
        assert snapshot.values["oidc_enabled"] is True
        assert snapshot.values["oidc_issuer_url"] == "https://issuer.example.test"
        assert snapshot.values["oidc_client_id"] == "dispatch-web"
        assert snapshot.values["oidc_redirect_uri"] == "https://app.example.test/cb"
        assert snapshot.values["attachment_max_bytes"] == 4096
        assert snapshot.values["retention_enabled"] is False
        assert snapshot.values["trusted_proxies"] == ["127.0.0.1", "10.0.0.0/8"]
        assert snapshot.secret_configured == {
            "oidc_client_secret": True,
            "smtp_password": False,
            "web_push_vapid_private_key": False,
        }
        row = await get_secret_row(db, "oidc_client_secret")
        assert row is not None
        assert "legacy-secret-value" not in row.ciphertext
        assert decrypt_secret(row.ciphertext, SETTINGS_KEY) == "legacy-secret-value"

    # Subsequent env changes are ignored: the one-time import already ran.
    monkeypatch.setenv("DISPATCH_ATTACHMENT_MAX_BYTES", "8192")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "new-env-secret")
    monkeypatch.setenv("DISPATCH_LOG_LEVEL", "error")
    imported_again = await run_legacy_env_import(session_factory, SETTINGS_KEY)
    assert imported_again is False
    async with session_factory() as db:
        snapshot = await get_settings_snapshot(db)
        assert snapshot.revision == 1
        assert snapshot.values["attachment_max_bytes"] == 4096
        assert snapshot.values["log_level"] == "info"
        row = await get_secret_row(db, "oidc_client_secret")
        assert row is not None
        assert decrypt_secret(row.ciphertext, SETTINGS_KEY) == "legacy-secret-value"


async def test_legacy_env_import_never_overrides_stored_values(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as db:
        await update_settings(
            db,
            expected_revision=0,
            raw_values={"log_level": "debug"},
            actor_user_id=None,
            settings_key=SETTINGS_KEY,
        )
    monkeypatch.setenv("DISPATCH_LOG_LEVEL", "error")
    monkeypatch.setenv("DISPATCH_COOKIE_SECURE", "true")
    imported = await run_legacy_env_import(session_factory, SETTINGS_KEY)
    assert imported is True
    async with session_factory() as db:
        snapshot = await get_settings_snapshot(db)
        assert snapshot.values["log_level"] == "debug"
        assert snapshot.values["cookie_secure"] is True
        row = await db.get(AppSettings, 1)
        assert row is not None and row.legacy_env_imported_at is not None


async def test_legacy_env_import_missing_key_skips_secret_without_leaking(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("DISPATCH_OIDC_ENABLED", "true")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "cannot-encrypt-me")
    monkeypatch.setenv("DISPATCH_COOKIE_SECURE", "true")
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        imported = await run_legacy_env_import(session_factory, SecretStr(""))
    assert imported is True
    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert "DISPATCH_OIDC_CLIENT_SECRET" in messages
    assert "cannot-encrypt-me" not in messages
    async with session_factory() as db:
        snapshot = await get_settings_snapshot(db)
        assert snapshot.values["cookie_secure"] is True
        assert snapshot.values["oidc_enabled"] is True
        assert snapshot.secret_configured == {
            "oidc_client_secret": False,
            "smtp_password": False,
            "web_push_vapid_private_key": False,
        }
        assert await list_secret_rows(db) == {}


async def test_startup_load_settings_imports_then_exposes_effective_settings(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DISPATCH_OIDC_ENABLED", "true")
    monkeypatch.setenv("DISPATCH_OIDC_ISSUER_URL", "https://issuer.example.test")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_ID", "dispatch-web")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "initial-legacy-secret")
    monkeypatch.setenv("DISPATCH_OIDC_REDIRECT_URI", "https://app.example.test/cb")
    base = _base(settings_key=SETTINGS_KEY)
    effective = await startup_load_settings(session_factory, base)
    assert effective.oidc_configured is True
    assert effective.oidc_client_secret.get_secret_value() == "initial-legacy-secret"

    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "changed-env-secret")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_ID", "changed-client")
    effective_again = await startup_load_settings(session_factory, base)
    assert effective_again.oidc_client_secret.get_secret_value() == "initial-legacy-secret"
    assert effective_again.oidc_client_id == "dispatch-web"


async def test_import_in_session_marks_marker_even_without_env(
    db_session: AsyncSession,
) -> None:
    assert await import_legacy_env_once(db_session, SETTINGS_KEY) is False
    await db_session.commit()
    row = await db_session.scalar(select(AppSettings))
    assert row is not None and row.legacy_env_imported_at is not None
    assert row.revision == 0


async def test_lifespan_imports_legacy_env_and_applies_startup_settings(
    database_url: str,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DISPATCH_OIDC_ENABLED", "true")
    monkeypatch.setenv("DISPATCH_OIDC_ISSUER_URL", "https://issuer.example.test")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_ID", "dispatch-web")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "lifespan-secret")
    monkeypatch.setenv("DISPATCH_OIDC_REDIRECT_URI", "https://app.example.test/cb")
    monkeypatch.setenv("DISPATCH_ENABLE_DOCS", "true")
    application = create_app(Settings(database_url=database_url, settings_key=SETTINGS_KEY))
    async with application.router.lifespan_context(application):
        assert application.state.settings.oidc_configured is True
        assert application.state.settings.enable_docs is True
        assert application.state.settings.oidc_client_secret.get_secret_value() == "lifespan-secret"
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            docs = await client.get("/docs")
            assert docs.status_code == 200, docs.text
            probe = await client.get("/api/v1/auth/oidc/config")
            assert probe.status_code == 200
            assert probe.json() == {"enabled": True}

    # Env changes after the one-time import are ignored on the next startup.
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_ID", "changed-client")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "changed-secret")
    application2 = create_app(Settings(database_url=database_url, settings_key=SETTINGS_KEY))
    async with application2.router.lifespan_context(application2):
        assert application2.state.settings.oidc_client_id == "dispatch-web"
        assert (
            application2.state.settings.oidc_client_secret.get_secret_value() == "lifespan-secret"
        )
