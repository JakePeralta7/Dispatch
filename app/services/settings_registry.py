"""Structured registry of UI-owned runtime settings.

Single source of truth for defaults, validation bounds/enums, section
grouping, secret/restart metadata, and the bootstrap-only read-only key
set. Consumed by the settings service (validation/effective overlay) and
the admin settings API (GET metadata/PUT validation).

Restart-required metadata is audited against the actual consumption paths:

* `enable_docs` -- FastAPI docs routes are wired from the startup snapshot.
* `log_level` -- applied to the root logger in the startup lifespan.
* `retention_*` -- the in-process retention loop starts with startup values.
* Request-scoped fields (`trusted_proxies`, `cookie_secure`,
  `attachment_max_bytes`, and the OIDC fields) are live because PUT
  refreshes `app.state.settings`, which their request paths read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

FieldType = Literal["boolean", "string", "integer", "enum", "list"]


@dataclass(frozen=True, slots=True)
class SettingField:
    key: str
    section: str
    label: str
    description: str
    type: FieldType
    default: Any
    secret: bool = False
    restart_required: bool = False
    options: tuple[str, ...] | None = None
    min: int | None = None
    max: int | None = None


@dataclass(frozen=True, slots=True)
class SettingSection:
    id: str
    title: str
    description: str
    fields: tuple[SettingField, ...]


_ETC = "Restart the app process to apply."

_GENERAL_FIELDS = (
    SettingField(
        key="log_level",
        section="general",
        label="Log level",
        description=f"Minimum level for structured application logs. {_ETC}",
        type="enum",
        default="info",
        restart_required=True,
        options=("debug", "info", "warning", "error", "critical"),
    ),
    SettingField(
        key="enable_docs",
        section="general",
        label="Serve API documentation",
        description=(
            "Serve /docs, /redoc and /openapi.json at runtime. The OpenAPI "
            f"spec is always exported at build time for the UI's types. {_ETC}"
        ),
        type="boolean",
        default=False,
        restart_required=True,
    ),
)

_OIDC_FIELDS = (
    SettingField(
        key="oidc_enabled",
        section="oidc",
        label="Enable single sign-on",
        description=(
            "Enable the OIDC authorization-code login flow. While disabled "
            "(or incompletely configured) the login and callback endpoints "
            "answer 404 and no issuer is contacted."
        ),
        type="boolean",
        default=False,
    ),
    SettingField(
        key="oidc_issuer_url",
        section="oidc",
        label="Issuer URL",
        description=(
            "Issuer base URL. Discovery is fetched from "
            "<issuer>/.well-known/openid-configuration and its issuer must match."
        ),
        type="string",
        default="",
    ),
    SettingField(
        key="oidc_client_id",
        section="oidc",
        label="Client ID",
        description="Pre-registered OIDC client id for Dispatch at the issuer.",
        type="string",
        default="",
    ),
    SettingField(
        key="oidc_client_secret",
        section="oidc",
        label="Client secret",
        description=(
            "Confidential-client secret. Write-only: stored encrypted and never "
            "returned. Omit or send an empty string to keep, a non-empty string "
            "to replace, or null to clear."
        ),
        type="string",
        default="",
        secret=True,
    ),
    SettingField(
        key="oidc_redirect_uri",
        section="oidc",
        label="Redirect URI",
        description=(
            "Exact callback URL registered with the issuer; never derived from request headers."
        ),
        type="string",
        default="",
    ),
)

_NETWORK_FIELDS = (
    SettingField(
        key="trusted_proxies",
        section="network",
        label="Trusted proxies",
        description=(
            "Reverse proxy addresses/CIDRs whose X-Forwarded-* headers are "
            "believed for request-time client IP and cookie decisions. Empty "
            "trusts nobody."
        ),
        type="list",
        default=[],
    ),
    SettingField(
        key="cookie_secure",
        section="network",
        label="Secure cookies",
        description=(
            "Mark session and CSRF cookies Secure. HTTPS requests and trusted "
            "proxies forwarding https also enable Secure automatically."
        ),
        type="boolean",
        default=False,
    ),
)

_ATTACHMENT_FIELDS = (
    SettingField(
        key="attachment_max_bytes",
        section="attachments",
        label="Maximum upload size (bytes)",
        description="Largest single attachment upload accepted.",
        type="integer",
        default=25 * 1024 * 1024,
        min=1,
    ),
)

_RETENTION_FIELDS = (
    SettingField(
        key="retention_enabled",
        section="retention",
        label="Enable retention sweeps",
        description=f"Sweep aged activity/inbox rows and expired sessions. {_ETC}",
        type="boolean",
        default=True,
        restart_required=True,
    ),
    SettingField(
        key="retention_activity_days",
        section="retention",
        label="Activity retention (days)",
        description=(
            "Age in days after which activity/inbox rows are swept; 0 retains "
            f"activity forever. {_ETC}"
        ),
        type="integer",
        default=90,
        restart_required=True,
        min=0,
    ),
    SettingField(
        key="retention_interval_seconds",
        section="retention",
        label="Sweep interval (seconds)",
        description=f"Seconds between retention ticks. {_ETC}",
        type="integer",
        default=900,
        restart_required=True,
        min=1,
    ),
    SettingField(
        key="retention_batch_size",
        section="retention",
        label="Batch size",
        description=f"Rows deleted per transaction. {_ETC}",
        type="integer",
        default=500,
        restart_required=True,
        min=1,
    ),
    SettingField(
        key="retention_max_per_run",
        section="retention",
        label="Maximum rows per tick",
        description=f"Primary rows deleted per table per tick. {_ETC}",
        type="integer",
        default=5000,
        restart_required=True,
        min=1,
    ),
)

SECTIONS: tuple[SettingSection, ...] = (
    SettingSection(
        id="general",
        title="General",
        description="Runtime logging and documentation controls.",
        fields=_GENERAL_FIELDS,
    ),
    SettingSection(
        id="oidc",
        title="Single sign-on",
        description=(
            "Optional OpenID Connect single sign-on. Disabled or incomplete "
            "configuration fails closed."
        ),
        fields=_OIDC_FIELDS,
    ),
    SettingSection(
        id="network",
        title="Network and cookies",
        description="Request-time proxy trust and secure-cookie posture.",
        fields=_NETWORK_FIELDS,
    ),
    SettingSection(
        id="attachments",
        title="Attachments",
        description="Attachment upload limits.",
        fields=_ATTACHMENT_FIELDS,
    ),
    SettingSection(
        id="retention",
        title="Retention",
        description="Finite-retention sweep scheduling and bounds.",
        fields=_RETENTION_FIELDS,
    ),
)

FIELDS: tuple[SettingField, ...] = tuple(field for section in SECTIONS for field in section.fields)

FIELD_BY_KEY: dict[str, SettingField] = {field.key: field for field in FIELDS}

SECRET_KEYS: tuple[str, ...] = tuple(field.key for field in FIELDS if field.secret)
NON_SECRET_KEYS: tuple[str, ...] = tuple(field.key for field in FIELDS if not field.secret)

#: Deployment/bootstrap keys that are never writable through the settings API.
#: Unknown keys are rejected as unknown; these produce an explicit read-only error.
READ_ONLY_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "bind_host",
        "bind_port",
        "database_url",
        "db_pool_size",
        "db_max_overflow",
        "db_pool_timeout_seconds",
        "db_pool_recycle_seconds",
        "db_statement_timeout_ms",
        "attachment_dir",
        "storage_backend",
        "event_bus",
        "settings_key",
        "backup_dir",
        "pg_dump_bin",
        *(f"{key}_configured" for key in SECRET_KEYS),
    }
)

_URL_STRING_KEYS = frozenset({"oidc_issuer_url", "oidc_redirect_uri"})


def default_value(field: SettingField) -> Any:
    """A fresh copy of *field*'s code default (lists are never shared)."""
    if isinstance(field.default, list):
        return list(field.default)
    return field.default


def default_runtime_values() -> dict[str, Any]:
    return {field.key: default_value(field) for field in FIELDS if not field.secret}


def _validate_url(value: str) -> None:
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        raise ValueError("must be an absolute http(s) URL")


def normalize_value(field: SettingField, value: Any) -> Any:
    """Validate and normalize one non-secret runtime value; raises ValueError."""
    if field.type == "boolean":
        if not isinstance(value, bool):
            raise ValueError("must be a boolean")
        return value
    if field.type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("must be an integer")
        if field.min is not None and value < field.min:
            raise ValueError(f"must be at least {field.min}")
        if field.max is not None and value > field.max:
            raise ValueError(f"must be at most {field.max}")
        return value
    if field.type == "enum":
        if not isinstance(value, str):
            raise ValueError("must be a string")
        normalized = value.strip().lower()
        options = field.options or ()
        if normalized not in options:
            raise ValueError(f"must be one of: {', '.join(options)}")
        return normalized
    if field.type == "string":
        if not isinstance(value, str):
            raise ValueError("must be a string")
        normalized = value.strip()
        if field.key == "oidc_issuer_url":
            normalized = normalized.rstrip("/")
        if field.key in _URL_STRING_KEYS and normalized:
            _validate_url(normalized)
        return normalized
    if field.type == "list":
        if not isinstance(value, list):
            raise ValueError("must be a list of strings")
        normalized_items: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("must be a list of strings")
            stripped = item.strip()
            if stripped:
                normalized_items.append(stripped)
        return normalized_items
    raise ValueError("unsupported setting type")


def coerce_legacy_env_value(field: SettingField, raw: str) -> Any:
    """Coerce a legacy string env value into the JSON shape for validation."""
    if field.secret:
        return raw
    if field.type == "boolean":
        lowered = raw.strip().lower()
        if lowered in {"1", "true", "t", "yes", "y", "on"}:
            return True
        if lowered in {"0", "false", "f", "no", "n", "off"}:
            return False
        raise ValueError("must be a boolean")
    if field.type == "integer":
        try:
            return int(raw.strip())
        except ValueError as exc:
            raise ValueError("must be an integer") from exc
    if field.type == "list":
        return [item.strip() for item in raw.split(",") if item.strip()]
    return raw
