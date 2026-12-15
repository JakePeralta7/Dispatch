"""Deployment-only settings, read from the environment (or a local `.env`).

Environment variables are plumbing only: bind address/port, the database
DSN, where attachment files live on disk, which reverse proxies are
trusted, whether cookies are Secure, and the log level. Operator and
application configuration lives in the database/UI, never here. In
particular there is no environment-supplied setup token: first-run
access uses a per-boot token minted at startup (see `AGENTS.md`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error", "critical"]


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
    # from the discrete DATABASE_* variables (with a required password).
    database_url: str = Field(
        default="postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch",
        validation_alias=AliasChoices("DATABASE_URL", "DISPATCH_DATABASE_URL"),
    )
    # Connection-pool budget (deployment plumbing; see README "Database
    # connection budget" for the arithmetic against Postgres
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
    # app/auth/oidc.py and the README "Single sign-on" section). Default OFF:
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
    # the /api/v1/auth/oidc/callback path on the host the operator serves.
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
    # default: the spec is exported at build time to web/openapi.json for
    # the UI's generated types. Set true only for local/trusted debugging.
    enable_docs: bool = Field(
        default=False,
        validation_alias=AliasChoices("DISPATCH_ENABLE_DOCS", "ENABLE_DOCS"),
    )
    # Finite retention sweeps (DP8; see app/retention.py and the README
    # "Retention sweeps" section). Default ON in code: activity/inbox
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

    @field_validator("oidc_issuer_url", mode="before")
    @classmethod
    def _strip_oidc_issuer(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().rstrip("/")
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

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def _parse_trusted_proxies(cls, value: Any) -> Any:
        """Accept a comma-separated string or a JSON array; blank means none."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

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


# Process-wide settings for the `python -m app` entrypoint. Tests and the
# app factory accept an explicit instance instead of touching this one.
settings = Settings()
