"""Runtime settings service: snapshot, optimistic update, secrets, import.

The database settings document overlays code defaults onto the bootstrap
Settings to produce the effective request-time snapshot. PUT is
all-or-nothing and guarded by the global revision (conditional UPDATE
with 409 on mismatch). Secrets are encrypted with the bootstrap
`DISPATCH_SETTINGS_KEY`, write-only in responses, and fail closed when
the key is missing/corrupt. Legacy runtime env vars are imported once at
startup (never overriding stored values) and ignored afterwards.

Single-replica design (pinned in compose): PUT refreshes the calling
process's `app.state.settings` immediately; there is no multi-replica
cache invalidation, matching the existing in-process realtime event bus.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import RUNTIME_SETTING_KEYS, Settings, usable_settings_key
from app.errors import AppError
from app.models import utcnow
from app.services import settings_store as store
from app.services.settings_crypto import (
    SettingsCryptoError,
    SettingsKeyMissingError,
    decrypt_secret,
    encrypt_secret,
)
from app.services.settings_registry import (
    FIELD_BY_KEY,
    FIELDS,
    NON_SECRET_KEYS,
    READ_ONLY_SETTING_KEYS,
    SECRET_KEYS,
    SettingField,
    default_runtime_values,
)

logger = logging.getLogger("dispatch.settings")

# Runtime keys are kept in sync with the Settings model fields; this check
# fails fast if a field is added/removed without updating the registry.
_REGISTRY_KEY_SET = frozenset(field.key for field in FIELDS)
if _REGISTRY_KEY_SET != frozenset(RUNTIME_SETTING_KEYS):  # pragma: no cover
    raise RuntimeError("runtime settings registry and RUNTIME_SETTING_KEYS drifted")


@dataclass(frozen=True, slots=True)
class SettingsSnapshot:
    """Safe GET view of the stored settings document (never secret values)."""

    revision: int
    values: dict[str, Any]
    secret_configured: dict[str, bool]
    stored_keys: frozenset[str]
    updated_at: datetime | None
    updated_by_user_id: int | None
    legacy_env_imported_at: datetime | None


@dataclass(frozen=True, slots=True)
class SettingsUpdateResult:
    revision: int
    snapshot: SettingsSnapshot
    restart_required: list[str]
    changed_keys: list[str]


def _validation_error(fields: dict[str, list[str]]) -> AppError:
    return AppError(
        "validation_error",
        "Request validation failed.",
        422,
        fields=fields,
    )


def _conflict_error() -> AppError:
    return AppError(
        "settings_conflict",
        "Settings changed since they were loaded. Reload and try again.",
        409,
    )


def _key_missing_error(field_keys: list[str]) -> AppError:
    detail = (
        "Settings encryption key DISPATCH_SETTINGS_KEY is not configured on the "
        "server; secrets cannot be saved or cleared."
    )
    return AppError(
        "settings_key_missing",
        "Settings encryption key is not configured.",
        503,
        fields={key: [detail] for key in field_keys},
    )


def _settings_key_usable(settings_key: str | SecretStr | None) -> bool:
    if not usable_settings_key(settings_key):
        return False
    try:
        return encrypt_secret("", settings_key) != ""
    except SettingsCryptoError:
        return False


def _merge_stored_values(raw_values: object) -> dict[str, Any]:
    values = default_runtime_values()
    stored = raw_values if isinstance(raw_values, dict) else {}
    for field in FIELDS:
        if field.secret or field.key not in stored:
            continue
        try:
            values[field.key] = field.normalize(stored[field.key])
        except ValueError:
            logger.warning(
                "stored runtime setting %s is invalid; using code default",
                field.key,
            )
    return values


async def get_settings_snapshot(db: AsyncSession) -> SettingsSnapshot:
    """Current revision, defaults+stored non-secret values, secret booleans."""
    row = await store.get_settings_row(db)
    raw_values = row.values if row is not None and isinstance(row.values, dict) else {}
    values = _merge_stored_values(raw_values)
    secret_rows = await store.list_secret_rows(db)
    secret_configured = {key: key in secret_rows for key in SECRET_KEYS}
    stored_keys = frozenset(key for key in NON_SECRET_KEYS if key in raw_values)
    return SettingsSnapshot(
        revision=int(row.revision) if row is not None else 0,
        values=values,
        secret_configured=secret_configured,
        stored_keys=stored_keys,
        updated_at=row.updated_at if row is not None else None,
        updated_by_user_id=row.updated_by_user_id if row is not None else None,
        legacy_env_imported_at=row.legacy_env_imported_at if row is not None else None,
    )


async def update_settings(
    db: AsyncSession,
    *,
    expected_revision: int,
    raw_values: dict[str, Any],
    actor_user_id: int | None,
    settings_key: str | SecretStr | None,
) -> SettingsUpdateResult:
    """Validate and atomically persist runtime settings (all-or-nothing)."""
    errors: dict[str, list[str]] = {}
    normalized_updates: dict[str, Any] = {}
    secret_actions: dict[str, tuple[str, str | None]] = {}

    for key, raw in raw_values.items():
        if key in READ_ONLY_SETTING_KEYS:
            errors.setdefault(key, []).append(
                "This setting is deployment-managed (bootstrap environment) and is read-only."
            )
            continue
        field: SettingField | None = FIELD_BY_KEY.get(key)
        if field is None:
            errors.setdefault(key, []).append("Unknown setting.")
            continue
        if field.secret:
            if raw is None:
                secret_actions[key] = ("clear", None)
            elif not isinstance(raw, str):
                errors.setdefault(key, []).append("Must be a string or null.")
            elif raw == "":
                # Omitted or blank keeps the stored secret (write-only).
                continue
            else:
                secret_actions[key] = ("set", raw)
            continue
        try:
            normalized_updates[key] = field.normalize(raw)
        except ValueError as exc:
            errors.setdefault(key, []).append(str(exc))

    enforcement = normalized_updates.get("mfa_enforcement")
    if (
        isinstance(enforcement, str)
        and enforcement != "off"
        and not _settings_key_usable(settings_key)
    ):
        errors.setdefault("mfa_enforcement", []).append(
            "Set DISPATCH_SETTINGS_KEY before enabling MFA enforcement: "
            "without it users cannot enroll and could be locked out."
        )
    if errors:
        raise _validation_error(errors)

    secret_fields_to_set = [
        key for key, (action, _value) in secret_actions.items() if action == "set"
    ]
    encrypted_secrets: dict[str, str] = {}
    if secret_fields_to_set:
        if not _settings_key_usable(settings_key):
            raise _key_missing_error(secret_fields_to_set)
        for key in secret_fields_to_set:
            _action, plaintext = secret_actions[key]
            if plaintext is None:
                continue
            try:
                encrypted_secrets[key] = encrypt_secret(plaintext, settings_key)
            except SettingsKeyMissingError as exc:
                raise _key_missing_error(secret_fields_to_set) from exc
            except SettingsCryptoError as exc:
                raise _key_missing_error(secret_fields_to_set) from exc

    try:
        await store.ensure_settings_row(db)
        row = await store.get_settings_row(db)
        current_revision = int(row.revision) if row is not None else 0
        if current_revision != expected_revision:
            await db.rollback()
            raise _conflict_error()
        existing_values = (
            dict(row.values) if row is not None and isinstance(row.values, dict) else {}
        )
        new_values = dict(existing_values)
        new_values.update(normalized_updates)
        new_revision = await store.optimistic_update(
            db,
            expected_revision=expected_revision,
            values=new_values,
            actor_user_id=actor_user_id,
        )
        if new_revision is None:
            await db.rollback()
            raise _conflict_error()
        for key, (action, _plaintext) in secret_actions.items():
            if action == "set":
                await store.upsert_secret(
                    db,
                    key=key,
                    ciphertext=encrypted_secrets[key],
                    actor_user_id=actor_user_id,
                )
            elif action == "clear":
                await store.delete_secret(db, key)
        secret_rows = await store.list_secret_rows(db)
        await db.commit()
    except AppError:
        raise
    except Exception:
        await db.rollback()
        raise

    values = _merge_stored_values(new_values)
    touched_keys = list(raw_values.keys())
    restart_required = sorted(
        key
        for key in touched_keys
        if (field := FIELD_BY_KEY.get(key)) is not None and field.restart_required
    )
    snapshot = SettingsSnapshot(
        revision=new_revision,
        values=values,
        secret_configured={key: key in secret_rows for key in SECRET_KEYS},
        stored_keys=frozenset(key for key in NON_SECRET_KEYS if key in new_values),
        updated_at=utcnow(),
        updated_by_user_id=actor_user_id,
        legacy_env_imported_at=row.legacy_env_imported_at if row is not None else None,
    )
    # Names-only audit log: never includes values, secret plaintext,
    # ciphertext, or the encryption key.
    logger.info(
        "runtime settings updated revision=%s actor_id=%s keys=%s",
        new_revision,
        actor_user_id,
        ",".join(sorted(touched_keys)) or "-",
    )
    return SettingsUpdateResult(
        revision=new_revision,
        snapshot=snapshot,
        restart_required=restart_required,
        changed_keys=sorted(touched_keys),
    )


def apply_runtime_values(
    base_settings: Settings,
    values: dict[str, Any],
    secret_values: dict[str, str] | None = None,
) -> Settings:
    """Build an effective Settings snapshot from validated runtime values."""
    updates: dict[str, Any] = {}
    for field in FIELDS:
        if field.secret:
            plaintext = (secret_values or {}).get(field.key, "")
            updates[field.key] = SecretStr(plaintext)
        elif field.key in values:
            updates[field.key] = field.normalize(values[field.key])
        else:
            updates[field.key] = default_runtime_values()[field.key]
    return base_settings.model_copy(update=updates)


async def load_effective_settings(db: AsyncSession, base_settings: Settings) -> Settings:
    """Overlay stored runtime values + decrypted secrets onto bootstrap settings.

    Stored secrets that cannot be decrypted (missing or wrong key) fail
    closed as an empty secret and log only the field name and error type;
    ciphertext/plaintext/key material is never logged.
    """
    snapshot = await get_settings_snapshot(db)
    secret_rows = await store.list_secret_rows(db)
    updates: dict[str, Any] = {key: snapshot.values[key] for key in NON_SECRET_KEYS}
    for key in SECRET_KEYS:
        secret_value = ""
        ciphertext = secret_rows.get(key)
        if ciphertext:
            try:
                secret_value = decrypt_secret(ciphertext, base_settings.settings_key)
            except SettingsCryptoError as exc:
                logger.warning(
                    "stored setting secret %s unavailable; failing closed (%s)",
                    key,
                    type(exc).__name__,
                )
                secret_value = ""
                if key == "oidc_client_secret":
                    # Never silently downgrade a stored confidential-client
                    # secret to an empty/public-client configuration.
                    updates["oidc_enabled"] = False
        updates[key] = SecretStr(secret_value)
    return base_settings.model_copy(update=updates)


async def reload_effective_settings(
    session_factory: async_sessionmaker[AsyncSession],
    base_settings: Settings,
) -> Settings:
    async with session_factory() as db:
        return await load_effective_settings(db, base_settings)


def _present_legacy_env() -> dict[str, tuple[str, str]]:
    """Map runtime key -> (env var name, raw value) for first matching alias."""
    found: dict[str, tuple[str, str]] = {}
    for field in FIELDS:
        for candidate in (
            f"DISPATCH_{field.key.upper()}",
            field.key.upper(),
        ):
            if candidate in os.environ:
                found[field.key] = (candidate, os.environ[candidate])
                break
    return found


async def import_legacy_env_once(
    db: AsyncSession,
    settings_key: str | SecretStr | None,
) -> bool:
    """Import legacy runtime env values once into the DB; never overwrite.

    Returns True when values or secrets were imported. Runs under the
    settings row lock and sets `legacy_env_imported_at` even when no env
    is present, so later env changes are ignored permanently.
    """
    await store.ensure_settings_row(db)
    row = await store.get_settings_row(db, for_update=True)
    if row is None:  # pragma: no cover - ensure just inserted it
        raise RuntimeError("settings document row is missing")
    present = _present_legacy_env()
    present_names = sorted(name for name, _value in present.values())
    if row.legacy_env_imported_at is not None:
        if present_names:
            logger.info(
                "legacy runtime environment variables are ignored; settings are database-owned: %s",
                ", ".join(present_names),
            )
        return False

    existing_values = dict(row.values) if isinstance(row.values, dict) else {}
    imported_values = dict(existing_values)
    existing_secret_keys = set((await store.list_secret_rows(db)).keys())
    secret_writes: list[tuple[str, str]] = []
    imported_keys: list[str] = []

    for field in FIELDS:
        if field.key not in present:
            continue
        env_name, raw = present[field.key]
        if field.secret:
            if raw == "" or field.key in existing_secret_keys:
                continue
            if not _settings_key_usable(settings_key):
                logger.warning(
                    "legacy runtime environment variable %s was not imported: "
                    "settings encryption key is not configured",
                    env_name,
                )
                continue
            try:
                ciphertext = encrypt_secret(raw, settings_key)
            except SettingsCryptoError as exc:
                logger.warning(
                    "legacy runtime environment variable %s was not imported: %s",
                    env_name,
                    type(exc).__name__,
                )
                continue
            secret_writes.append((field.key, ciphertext))
            imported_keys.append(field.key)
            continue
        if field.key in existing_values:
            continue
        try:
            coerced = field.coerce_env(raw)
            imported_values[field.key] = field.normalize(coerced)
        except ValueError:
            logger.warning(
                "legacy runtime environment variable %s was ignored: invalid value",
                env_name,
            )
            continue
        imported_keys.append(field.key)

    now = utcnow()
    row.values = imported_values
    row.legacy_env_imported_at = now
    if imported_keys:
        row.revision = row.revision + 1
        row.updated_at = now
        row.updated_by_user_id = None
    for key, ciphertext in secret_writes:
        await store.upsert_secret(
            db,
            key=key,
            ciphertext=ciphertext,
            actor_user_id=None,
        )
    await db.flush()
    if present_names:
        # Names-only warning: never log legacy env values (especially the
        # OIDC client secret).
        logger.warning(
            "importing legacy runtime environment variables into database settings once: %s",
            ", ".join(present_names),
        )
    return bool(imported_keys)


async def run_legacy_env_import(
    session_factory: async_sessionmaker[AsyncSession],
    settings_key: str | SecretStr | None,
) -> bool:
    async with session_factory() as db:
        imported = await import_legacy_env_once(db, settings_key)
        await db.commit()
    return imported


async def startup_load_settings(
    session_factory: async_sessionmaker[AsyncSession],
    base_settings: Settings,
) -> Settings:
    """Lifespan startup: one-time legacy env import, then effective overlay."""
    await run_legacy_env_import(session_factory, base_settings.settings_key)
    return await reload_effective_settings(session_factory, base_settings)
