"""Process settings: bootstrap env-only values plus runtime code defaults.

Two configuration classes are enforced here (see the repo AGENTS.md and
the unified settings standard):

* **Bootstrap env-only** -- deployment plumbing read from the environment
  (or a local `.env`): bind host/port, database URL and pool/timeouts,
  attachment directory, storage/event bus backend names, and the
  settings-store encryption key (`DISPATCH_SETTINGS_KEY`). These are
  never editable from the UI.
* **Runtime UI-owned** -- OIDC/SSO, trusted proxies, cookie security,
  docs flag, log level, attachment size cap, and retention controls. Their
  values live in the database settings store and are edited by instance
  admins through `/api/v1/settings`. The fields remain on Settings as
  the effective request-time snapshot (code defaults overlaid with the
  database values by `app.services.settings`), but environment variables
  for them are filtered out at the settings source and are never live
  configuration. A legacy env value is imported once at startup by the
  settings service; afterwards the environment is ignored.

In particular there is no environment-supplied setup token: first-run
access uses a per-boot token minted at startup (see `AGENTS.md`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    EnvSettingsSource,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from app.defaults import DEFAULT_DATABASE_URL

LogLevel = Literal["debug", "info", "warning", "error", "critical"]
SmtpSecurity = Literal["starttls", "ssl", "none"]
MfaEnforcement = Literal["off", "admins", "all"]

#: Runtime setting keys moved to the database/UI. Their environment
#: variables (both spellings) are deliberately ignored by the bootstrap
#: Settings source; the settings service imports legacy values once.
RUNTIME_SETTING_KEYS: tuple[str, ...] = (
    "trusted_proxies",
    "cookie_secure",
    "oidc_enabled",
    "oidc_issuer_url",
    "oidc_client_id",
    "oidc_client_secret",
    "oidc_redirect_uri",
    "log_level",
    "enable_docs",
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
)

#: Every legacy env variable spelling for the moved runtime keys.
LEGACY_RUNTIME_ENV_NAMES: frozenset[str] = frozenset(
    name for key in RUNTIME_SETTING_KEYS for name in (f"DISPATCH_{key.upper()}", key.upper())
)


def usable_settings_key(value: str | SecretStr | None) -> bool:
    """Whether the bootstrap settings key can encrypt secrets.

    One shared length rule for the settings service and the auth-layer MFA
    policy; callers that need the actual cipher check add their own guard.
    """
    if isinstance(value, SecretStr):
        raw = value.get_secret_value()
    elif isinstance(value, str):
        raw = value
    else:
        return False
    return len(raw.strip()) >= 32


def _drop_runtime_env(data: dict[str, Any]) -> dict[str, Any]:
    """Drop moved-runtime env vars from a pydantic-settings source mapping."""
    return {
        key: value
        for key, value in data.items()
        if str(key).upper() not in LEGACY_RUNTIME_ENV_NAMES
    }


class _RuntimeFilteredEnvSource(EnvSettingsSource):
    """Environment source that never yields moved runtime settings."""

    def __call__(self) -> dict[str, Any]:
        return _drop_runtime_env(super().__call__())


class _RuntimeFilteredDotEnvSource(DotEnvSettingsSource):
    """`.env` source that never yields moved runtime settings."""

    def __call__(self) -> dict[str, Any]:
        return _drop_runtime_env(super().__call__())


class Settings(BaseSettings):
    """Process settings sourced exclusively from deployment env vars."""

    # Extra keys are ignored, not rejected: a developer's `.env` is shared
    # with Compose interpolation (e.g. `DATABASE_PASSWORD`), which may carry
    # keys this app does not consume. A stray key must never block startup.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        validate_assignment=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Filter moved runtime env vars out of env and `.env` sources.

        Bootstrap settings still come from the environment (and `.env`),
        while runtime settings are code defaults overlaid from the database
        store only; legacy runtime env values are imported once by the
        settings service rather than read live here.
        """
        env_file = cls.model_config.get("env_file")
        env_file_encoding = cls.model_config.get("env_file_encoding", "utf-8")
        return (
            init_settings,
            _RuntimeFilteredEnvSource(settings_cls),
            _RuntimeFilteredDotEnvSource(
                settings_cls,
                env_file=env_file,
                env_file_encoding=env_file_encoding,
            ),
            file_secret_settings,
        )

    bind_host: str = Field(
        default="127.0.0.1",
        validation_alias=AliasChoices("DISPATCH_BIND_HOST", "BIND_HOST"),
    )
    bind_port: int = Field(
        default=8000,
        ge=1,
        le=65535,
        validation_alias=AliasChoices("DISPATCH_BIND_PORT", "BIND_PORT"),
    )
    # Local-development default only; Compose always assembles DATABASE_URL
    # from the discrete DATABASE_* variables (with a required password). The
    # literal lives once in app/defaults.py (DEFAULT_DATABASE_URL) so settings
    # and the lifespan-free fallback can never drift.
    database_url: str = Field(
        default=DEFAULT_DATABASE_URL,
        validation_alias=AliasChoices("DATABASE_URL", "DISPATCH_DATABASE_URL"),
    )
    # Connection-pool budget (deployment plumbing; see docs/database.md
    # for the arithmetic against Postgres
    # ``max_connections``). ``app.db.create_engine`` defaults pin these same
    # values for URL-only callers. ``db_statement_timeout_ms`` is a per-
    # connection server-side query bound (0 disables); the migration role
    # always runs with 0 regardless of this setting.
    db_pool_size: int = Field(
        default=10,
        ge=1,
        validation_alias=AliasChoices("DISPATCH_DB_POOL_SIZE", "DB_POOL_SIZE"),
    )
    db_max_overflow: int = Field(
        default=5,
        ge=0,
        validation_alias=AliasChoices("DISPATCH_DB_MAX_OVERFLOW", "DB_MAX_OVERFLOW"),
    )
    db_pool_timeout_seconds: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices(
            "DISPATCH_DB_POOL_TIMEOUT_SECONDS", "DB_POOL_TIMEOUT_SECONDS"
        ),
    )
    db_pool_recycle_seconds: int = Field(
        default=3600,
        ge=1,
        validation_alias=AliasChoices(
            "DISPATCH_DB_POOL_RECYCLE_SECONDS", "DB_POOL_RECYCLE_SECONDS"
        ),
    )
    db_statement_timeout_ms: int = Field(
        default=60_000,
        ge=0,
        validation_alias=AliasChoices(
            "DISPATCH_DB_STATEMENT_TIMEOUT_MS", "DB_STATEMENT_TIMEOUT_MS"
        ),
    )
    attachment_dir: Path = Field(
        default=Path("data/attachments"),
        validation_alias=AliasChoices("DISPATCH_ATTACHMENT_DIR", "ATTACHMENT_DIR"),
    )
    attachment_max_bytes: int = Field(
        default=25 * 1024 * 1024,
        ge=1,
        validation_alias=AliasChoices("DISPATCH_ATTACHMENT_MAX_BYTES", "ATTACHMENT_MAX_BYTES"),
    )
    # Soft cap on enabled custom fields per project (the workspace library is
    # unbounded). A project admin can raise it from runtime settings; the
    # default matches Asana's 100-field project limit.
    custom_fields_per_project_limit: int = Field(
        default=100,
        ge=1,
        le=1000,
        validation_alias=AliasChoices(
            "DISPATCH_CUSTOM_FIELDS_PER_PROJECT_LIMIT", "CUSTOM_FIELDS_PER_PROJECT_LIMIT"
        ),
    )
    # Byte-storage and event-bus implementations, selected by name at
    # app startup (see app.storage.STORAGE_BACKENDS / app.events.EVENT_BUSES).
    # Defaults are today's only implementations; an unknown name fails
    # startup naming the valid keys.
    storage_backend: str = Field(
        default="local",
        validation_alias=AliasChoices("DISPATCH_STORAGE_BACKEND", "STORAGE_BACKEND"),
    )
    event_bus: str = Field(
        default="inprocess",
        validation_alias=AliasChoices("DISPATCH_EVENT_BUS", "EVENT_BUS"),
    )
    # --- Outbound webhooks (bootstrap env-only deployment plumbing) ---
    # The dispatcher loop, request budget and SSRF policy are operator
    # concerns, not product settings: subscriptions themselves are managed
    # through the project API/UI. Private-network targets are denied unless
    # explicitly allowed here (see app.webhook_delivery).
    webhooks_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("DISPATCH_WEBHOOKS_ENABLED", "WEBHOOKS_ENABLED"),
    )
    webhook_dispatch_interval_seconds: int = Field(
        default=5,
        ge=1,
        validation_alias=AliasChoices(
            "DISPATCH_WEBHOOK_DISPATCH_INTERVAL_SECONDS", "WEBHOOK_DISPATCH_INTERVAL_SECONDS"
        ),
    )
    webhook_timeout_seconds: int = Field(
        default=10,
        ge=1,
        le=300,
        validation_alias=AliasChoices(
            "DISPATCH_WEBHOOK_TIMEOUT_SECONDS", "WEBHOOK_TIMEOUT_SECONDS"
        ),
    )
    webhook_max_attempts: int = Field(
        default=8,
        ge=1,
        le=50,
        validation_alias=AliasChoices("DISPATCH_WEBHOOK_MAX_ATTEMPTS", "WEBHOOK_MAX_ATTEMPTS"),
    )
    webhook_retry_base_seconds: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices(
            "DISPATCH_WEBHOOK_RETRY_BASE_SECONDS", "WEBHOOK_RETRY_BASE_SECONDS"
        ),
    )
    webhook_retry_max_seconds: int = Field(
        default=3600,
        ge=1,
        validation_alias=AliasChoices(
            "DISPATCH_WEBHOOK_RETRY_MAX_SECONDS", "WEBHOOK_RETRY_MAX_SECONDS"
        ),
    )
    webhook_allow_private_targets: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS", "WEBHOOK_ALLOW_PRIVATE_TARGETS"
        ),
    )
    webhook_allowed_hosts: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias=AliasChoices("DISPATCH_WEBHOOK_ALLOWED_HOSTS", "WEBHOOK_ALLOWED_HOSTS"),
    )
    # Bootstrap-only encryption key for UI-owned secrets stored in Postgres.
    # A high-entropy string of at least 32 characters; the Fernet key is
    # derived as urlsafe-base64(sha256(key)). Empty/unset disables secret
    # writes while settings GET/PUT of non-secret values still work; stored
    # secrets then fail closed. SecretStr keeps it out of reprs/logs.
    settings_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("DISPATCH_SETTINGS_KEY", "SETTINGS_KEY"),
    )
    # --- Runtime settings (UI-owned; env vars ignored by source filter) ---
    # Addresses/CIDRs of reverse proxies whose X-Forwarded-* headers are
    # believed. Empty (default) trusts nobody: the direct peer is used.
    # NoDecode: pydantic-settings would otherwise JSON-decode the env value,
    # so the comma-separated form Compose forwards would crash startup; the
    # raw string goes to the validator below instead (Ampy3 pattern).
    trusted_proxies: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias=AliasChoices("DISPATCH_TRUSTED_PROXIES", "TRUSTED_PROXIES"),
    )
    cookie_secure: bool = Field(
        default=False,
        validation_alias=AliasChoices("DISPATCH_COOKIE_SECURE", "COOKIE_SECURE"),
    )
    # Optional single sign-on (OIDC authorization-code flow; see
    # app/auth/oidc.py and docs/access-and-authentication.md). Default OFF:
    # password login posture is unchanged until an operator enables it.
    # All values are generic deployment plumbing supplied by the operator;
    # nothing issuer-specific is baked in. The client secret follows the
    # repo's other secrets (env/.env only, never committed) and is a
    # SecretStr so it cannot leak through reprs or logs.
    oidc_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("DISPATCH_OIDC_ENABLED", "OIDC_ENABLED"),
    )
    oidc_issuer_url: str = Field(
        default="",
        validation_alias=AliasChoices("DISPATCH_OIDC_ISSUER_URL", "OIDC_ISSUER_URL"),
    )
    oidc_client_id: str = Field(
        default="",
        validation_alias=AliasChoices("DISPATCH_OIDC_CLIENT_ID", "OIDC_CLIENT_ID"),
    )
    oidc_client_secret: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("DISPATCH_OIDC_CLIENT_SECRET", "OIDC_CLIENT_SECRET"),
    )
    # The exact callback URL registered with the operator's issuer, e.g.
    # the /api/auth/oidc/callback path on the host the operator serves.
    # The /api/v1/auth/oidc/callback path remains a compat alias.
    # It is never derived from request headers.
    oidc_redirect_uri: str = Field(
        default="",
        validation_alias=AliasChoices("DISPATCH_OIDC_REDIRECT_URI", "OIDC_REDIRECT_URI"),
    )
    log_level: LogLevel = Field(
        default="info",
        validation_alias=AliasChoices("DISPATCH_LOG_LEVEL", "LOG_LEVEL"),
    )
    # Runtime OpenAPI docs (/docs, /redoc, /openapi.json) are disabled by
    # default: the spec is exported at build time to contracts/openapi-v1.json for
    # the UI's generated types. Set true only for local/trusted debugging.
    enable_docs: bool = Field(
        default=False,
        validation_alias=AliasChoices("DISPATCH_ENABLE_DOCS", "ENABLE_DOCS"),
    )
    # Finite retention sweeps (DP8; see app/retention.py and the
    # docs/operations.md retention section). Default ON in code: activity/inbox
    # rows older than retention_activity_days are deleted in bounded,
    # metered batches by the lifespan loop, and expired sessions are
    # purged on their own expires_at. Live-host enablement is the
    # operator's deploy decision via these variables. Set
    # retention_enabled=false to disable every sweep, or
    # retention_activity_days=0 to retain activity forever (the
    # Gateway-style opt-out; sessions still purge when enabled).
    retention_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("DISPATCH_RETENTION_ENABLED", "RETENTION_ENABLED"),
    )
    retention_activity_days: int = Field(
        default=90,
        ge=0,
        validation_alias=AliasChoices(
            "DISPATCH_RETENTION_ACTIVITY_DAYS", "RETENTION_ACTIVITY_DAYS"
        ),
    )
    retention_interval_seconds: int = Field(
        default=900,
        ge=1,
        validation_alias=AliasChoices(
            "DISPATCH_RETENTION_INTERVAL_SECONDS", "RETENTION_INTERVAL_SECONDS"
        ),
    )
    retention_batch_size: int = Field(
        default=500,
        ge=1,
        validation_alias=AliasChoices("DISPATCH_RETENTION_BATCH_SIZE", "RETENTION_BATCH_SIZE"),
    )
    retention_max_per_run: int = Field(
        default=5000,
        ge=1,
        validation_alias=AliasChoices("DISPATCH_RETENTION_MAX_PER_RUN", "RETENTION_MAX_PER_RUN"),
    )
    # Background scheduler (app/scheduler.py): in-process loop started by the
    # lifespan, leader-elected with a Postgres advisory lock. The reminder
    # timezone decides which local day "due soon"/"overdue" compares against;
    # due-soon lead defaults to one day and a task-level 0 disables it.
    scheduler_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("DISPATCH_SCHEDULER_ENABLED", "SCHEDULER_ENABLED"),
    )
    scheduler_interval_seconds: int = Field(
        default=15,
        ge=1,
        validation_alias=AliasChoices(
            "DISPATCH_SCHEDULER_INTERVAL_SECONDS", "SCHEDULER_INTERVAL_SECONDS"
        ),
    )
    scheduler_batch_size: int = Field(
        default=50,
        ge=1,
        validation_alias=AliasChoices("DISPATCH_SCHEDULER_BATCH_SIZE", "SCHEDULER_BATCH_SIZE"),
    )
    scheduler_max_attempts: int = Field(
        default=5,
        ge=1,
        validation_alias=AliasChoices("DISPATCH_SCHEDULER_MAX_ATTEMPTS", "SCHEDULER_MAX_ATTEMPTS"),
    )
    reminder_due_soon_minutes: int = Field(
        default=1440,
        ge=0,
        le=10080,
        validation_alias=AliasChoices(
            "DISPATCH_REMINDER_DUE_SOON_MINUTES", "REMINDER_DUE_SOON_MINUTES"
        ),
    )
    reminder_overdue_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "DISPATCH_REMINDER_OVERDUE_ENABLED", "REMINDER_OVERDUE_ENABLED"
        ),
    )
    reminder_timezone: str = Field(
        default="UTC",
        validation_alias=AliasChoices("DISPATCH_REMINDER_TIMEZONE", "REMINDER_TIMEZONE"),
    )
    # Terminal webhook deliveries (succeeded/dead_letter) are pruned after
    # this many days (0 keeps them forever) and beyond this many rows per
    # subscription (0 disables the size cap). Pending rows are the outbox and
    # are never pruned.
    retention_webhook_delivery_days: int = Field(
        default=30,
        ge=0,
        validation_alias=AliasChoices(
            "DISPATCH_RETENTION_WEBHOOK_DELIVERY_DAYS", "RETENTION_WEBHOOK_DELIVERY_DAYS"
        ),
    )
    retention_webhook_delivery_max_per_subscription: int = Field(
        default=1000,
        ge=0,
        validation_alias=AliasChoices(
            "DISPATCH_RETENTION_WEBHOOK_DELIVERY_MAX_PER_SUBSCRIPTION",
            "RETENTION_WEBHOOK_DELIVERY_MAX_PER_SUBSCRIPTION",
        ),
    )

    # Security posture (E24): MFA enforcement policy and the dedicated
    # security audit log. Enforcement is read live at login; the audit
    # retention is consumed by the lifespan retention loop (restart).
    mfa_enforcement: MfaEnforcement = Field(
        default="off",
        validation_alias=AliasChoices("DISPATCH_MFA_ENFORCEMENT", "MFA_ENFORCEMENT"),
    )
    mfa_grace_days: int = Field(
        default=7,
        ge=0,
        le=90,
        validation_alias=AliasChoices("DISPATCH_MFA_GRACE_DAYS", "MFA_GRACE_DAYS"),
    )
    mfa_issuer: str = Field(
        default="Dispatch",
        validation_alias=AliasChoices("DISPATCH_MFA_ISSUER", "MFA_ISSUER"),
    )
    security_retention_days: int = Field(
        default=365,
        ge=0,
        validation_alias=AliasChoices(
            "DISPATCH_SECURITY_RETENTION_DAYS", "SECURITY_RETENTION_DAYS"
        ),
    )
    security_export_max_rows: int = Field(
        default=50000,
        ge=1,
        le=500000,
        validation_alias=AliasChoices(
            "DISPATCH_SECURITY_EXPORT_MAX_ROWS", "SECURITY_EXPORT_MAX_ROWS"
        ),
    )

    # Outbound email (E06): SMTP transport, notification digests and the
    # password-reset/invitation links all read this snapshot. The password is
    # a write-only encrypted runtime secret; it is never logged or returned.
    email_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("DISPATCH_EMAIL_ENABLED", "EMAIL_ENABLED"),
    )
    smtp_host: str = Field(
        default="",
        validation_alias=AliasChoices("DISPATCH_SMTP_HOST", "SMTP_HOST"),
    )
    smtp_port: int = Field(
        default=587,
        ge=1,
        le=65535,
        validation_alias=AliasChoices("DISPATCH_SMTP_PORT", "SMTP_PORT"),
    )
    smtp_security: SmtpSecurity = Field(
        default="starttls",
        validation_alias=AliasChoices("DISPATCH_SMTP_SECURITY", "SMTP_SECURITY"),
    )
    smtp_username: str = Field(
        default="",
        validation_alias=AliasChoices("DISPATCH_SMTP_USERNAME", "SMTP_USERNAME"),
    )
    smtp_password: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("DISPATCH_SMTP_PASSWORD", "SMTP_PASSWORD"),
    )
    smtp_from_address: str = Field(
        default="dispatch@localhost",
        validation_alias=AliasChoices("DISPATCH_SMTP_FROM_ADDRESS", "SMTP_FROM_ADDRESS"),
    )
    smtp_from_name: str = Field(
        default="Dispatch",
        validation_alias=AliasChoices("DISPATCH_SMTP_FROM_NAME", "SMTP_FROM_NAME"),
    )
    smtp_timeout_seconds: int = Field(
        default=15,
        ge=1,
        le=120,
        validation_alias=AliasChoices("DISPATCH_SMTP_TIMEOUT_SECONDS", "SMTP_TIMEOUT_SECONDS"),
    )
    public_base_url: str = Field(
        default="http://localhost:8000",
        validation_alias=AliasChoices("DISPATCH_PUBLIC_BASE_URL", "PUBLIC_BASE_URL"),
    )

    # Web Push (VAPID) for the installable PWA. The private key is a
    # write-only runtime secret encrypted with DISPATCH_SETTINGS_KEY; only the
    # public key is ever returned to the browser. Generate a pair with
    # `python -m app.cli generate-vapid-keys` and paste both into Settings.
    web_push_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("DISPATCH_WEB_PUSH_ENABLED", "WEB_PUSH_ENABLED"),
    )
    web_push_vapid_public_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "DISPATCH_WEB_PUSH_VAPID_PUBLIC_KEY", "WEB_PUSH_VAPID_PUBLIC_KEY"
        ),
    )
    web_push_vapid_private_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices(
            "DISPATCH_WEB_PUSH_VAPID_PRIVATE_KEY", "WEB_PUSH_VAPID_PRIVATE_KEY"
        ),
    )
    web_push_subject: str = Field(
        default="mailto:admin@localhost",
        validation_alias=AliasChoices("DISPATCH_WEB_PUSH_SUBJECT", "WEB_PUSH_SUBJECT"),
    )
    web_push_ttl_seconds: int = Field(
        default=86400,
        ge=0,
        le=2419200,
        validation_alias=AliasChoices("DISPATCH_WEB_PUSH_TTL_SECONDS", "WEB_PUSH_TTL_SECONDS"),
    )
    web_push_timeout_seconds: int = Field(
        default=10,
        ge=1,
        le=120,
        validation_alias=AliasChoices(
            "DISPATCH_WEB_PUSH_TIMEOUT_SECONDS", "WEB_PUSH_TIMEOUT_SECONDS"
        ),
    )

    @property
    def email_configured(self) -> bool:
        """True only when email is enabled and the transport is addressable.

        The SMTP password is deliberately not required (an open relay on a
        trusted network may not authenticate); a server that requires auth
        rejects at send time, which the outbox records.
        """
        return bool(
            self.email_enabled and self.smtp_host.strip() and self.smtp_from_address.strip()
        )

    @property
    def oidc_configured(self) -> bool:
        """True only when SSO is switched on and fully wired.

        The secret is deliberately not required here: a public client
        (PKCE-only) has none, and a confidential issuer rejects exchanges
        without one at token time. The pilot registers a confidential
        client, so operators set it; the code sends it when present.
        """
        return bool(
            self.oidc_enabled
            and self.oidc_issuer_url.strip()
            and self.oidc_client_id.strip()
            and self.oidc_redirect_uri.strip()
        )

    @model_validator(mode="before")
    @classmethod
    def _wrap_settings_key_input(cls, data: Any) -> Any:
        """Wrap raw settings-key input in SecretStr before field validation.

        Pydantic attaches the field's original input to validation errors;
        wrapping here ensures a rejected short/oversized key is represented
        only as SecretStr('**********') and never leaks raw key material
        into error strings, tracebacks, or logs.
        """
        if not isinstance(data, dict):
            return data
        for key in ("settings_key", "DISPATCH_SETTINGS_KEY", "SETTINGS_KEY"):
            if key in data and not isinstance(data[key], SecretStr):
                data = dict(data)
                data[key] = SecretStr(str(data[key] or ""))
        return data

    @field_validator("settings_key", mode="after")
    @classmethod
    def _validate_settings_key(cls, value: SecretStr) -> SecretStr:
        """Allow unset (blank) or require a high-entropy >=32-char key."""
        raw = value.get_secret_value().strip()
        if raw and len(raw) < 32:
            raise ValueError("DISPATCH_SETTINGS_KEY must be at least 32 characters when set")
        return SecretStr(raw)

    @field_validator("oidc_issuer_url", mode="before")
    @classmethod
    def _strip_oidc_issuer(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().rstrip("/")
        return value

    @field_validator("oidc_issuer_url", "oidc_redirect_uri")
    @classmethod
    def _validate_oidc_urls(cls, value: str) -> str:
        if not value:
            return value
        parts = urlsplit(value)
        if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
            raise ValueError("must be an absolute http(s) URL")
        return value

    @field_validator("oidc_client_id", "oidc_redirect_uri", mode="before")
    @classmethod
    def _strip_oidc_strings(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _lower_log_level(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.lower()
        return value

    @field_validator("storage_backend", "event_bus", mode="before")
    @classmethod
    def _lower_provider_name(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("trusted_proxies", "webhook_allowed_hosts", mode="before")
    @classmethod
    def _parse_comma_separated(cls, value: Any) -> Any:
        """Accept a comma-separated string or a JSON array; blank means none."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def _webhook_backoff_bounds(self) -> Settings:
        """The retry cap must not sit below the base delay."""
        if self.webhook_retry_max_seconds < self.webhook_retry_base_seconds:
            raise ValueError("webhook_retry_max_seconds must be >= webhook_retry_base_seconds")
        return self

    @model_validator(mode="after")
    def _pool_fits_startup_migration_lock(self) -> Settings:
        """Pool must hold the lock connection plus the migration connection.

        Startup serialises migrations on a session advisory lock held on
        its own pooled connection while Alembic runs on another
        (app.db._upgrade_with_recovery); a 1-connection pool would
        deadlock against itself waiting for the lock connection.
        """
        if self.db_pool_size + self.db_max_overflow < 2:
            raise ValueError(
                "db_pool_size + db_max_overflow must be at least 2: the startup "
                "migration lock needs one connection for the lock and one for "
                "the migration itself"
            )
        return self
