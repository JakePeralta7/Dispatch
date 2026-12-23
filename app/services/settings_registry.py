"""Structured registry of UI-owned runtime settings.

Single source of truth for defaults, validation bounds/enums, section
grouping, secret/restart metadata, and the bootstrap-only read-only key
set. Consumed by the settings service (validation/effective overlay) and
the admin settings API (GET metadata/PUT validation).

Each field is a small frozen-dataclass subclass that owns its behavior:
`normalize` (validate/normalize a JSON value), `coerce_env` (legacy env
string -> JSON shape) and `default_value` (fresh default copy). Key-specific
string rules are declared on the field itself (for example
`UrlField(strip_trailing_slash=True)` for the issuer) instead of being
hidden in a key set.

Restart-required metadata is audited against the actual consumption paths:

* `enable_docs` -- FastAPI docs routes are wired from the startup snapshot.
* `log_level` -- applied to the root logger in the startup lifespan.
* `retention_*` and `security_retention_days` -- the in-process retention
  loop starts with startup values.
* `scheduler_*` / `reminder_*` -- the in-process scheduler loop captures
  its snapshot when it starts.
* Request-scoped fields (`trusted_proxies`, `cookie_secure`,
  `attachment_max_bytes`, and the OIDC fields) are live because PUT
  refreshes `app.state.settings`, which their request paths read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FieldType = Literal["boolean", "string", "integer", "enum", "list"]


def _validate_url(value: str) -> None:
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        raise ValueError("must be an absolute http(s) URL")


@dataclass(frozen=True, slots=True)
class SettingField:
    """Metadata shared by every runtime setting; subclasses own the behavior."""

    key: str
    section: str
    label: str
    description: str
    default: Any
    restart_required: bool = False
    options: tuple[str, ...] | None = None
    min: int | None = None
    max: int | None = None

    type: ClassVar[FieldType]
    secret: ClassVar[bool] = False

    def __post_init__(self) -> None:
        if self.options is not None:
            raise ValueError(f"setting {self.key}: options is only valid for enum fields")
        if self.min is not None or self.max is not None:
            raise ValueError(f"setting {self.key}: min/max are only valid for integer fields")

    def normalize(self, value: Any) -> Any:
        raise NotImplementedError(f"{type(self).__name__} does not normalize values")

    def coerce_env(self, raw: str) -> Any:
        raise NotImplementedError(f"{type(self).__name__} does not coerce env values")

    def default_value(self) -> Any:
        return self.default


@dataclass(frozen=True, slots=True)
class BooleanField(SettingField):
    type: ClassVar[FieldType] = "boolean"

    def normalize(self, value: Any) -> Any:
        if not isinstance(value, bool):
            raise ValueError("must be a boolean")
        return value

    def coerce_env(self, raw: str) -> Any:
        lowered = raw.strip().lower()
        if lowered in {"1", "true", "t", "yes", "y", "on"}:
            return True
        if lowered in {"0", "false", "f", "no", "n", "off"}:
            return False
        raise ValueError("must be a boolean")


@dataclass(frozen=True, slots=True)
class IntegerField(SettingField):
    type: ClassVar[FieldType] = "integer"

    def __post_init__(self) -> None:
        if self.options is not None:
            raise ValueError(f"setting {self.key}: options is only valid for enum fields")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"setting {self.key}: min must not exceed max")

    def normalize(self, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("must be an integer")
        if self.min is not None and value < self.min:
            raise ValueError(f"must be at least {self.min}")
        if self.max is not None and value > self.max:
            raise ValueError(f"must be at most {self.max}")
        return value

    def coerce_env(self, raw: str) -> Any:
        try:
            return int(raw.strip())
        except ValueError as exc:
            raise ValueError("must be an integer") from exc


@dataclass(frozen=True, slots=True)
class EnumField(SettingField):
    type: ClassVar[FieldType] = "enum"

    def __post_init__(self) -> None:
        if not self.options:
            raise ValueError(f"setting {self.key}: enum fields require options")
        if self.min is not None or self.max is not None:
            raise ValueError(f"setting {self.key}: min/max are only valid for integer fields")

    def normalize(self, value: Any) -> Any:
        if not isinstance(value, str):
            raise ValueError("must be a string")
        normalized = value.strip().lower()
        options = self.options or ()
        if normalized not in options:
            raise ValueError(f"must be one of: {', '.join(options)}")
        return normalized

    def coerce_env(self, raw: str) -> Any:
        return raw


@dataclass(frozen=True, slots=True)
class StringField(SettingField):
    type: ClassVar[FieldType] = "string"

    def normalize(self, value: Any) -> Any:
        if not isinstance(value, str):
            raise ValueError("must be a string")
        return value.strip()

    def coerce_env(self, raw: str) -> Any:
        return raw


@dataclass(frozen=True, slots=True)
class UrlField(StringField):
    strip_trailing_slash: bool = False

    def normalize(self, value: Any) -> Any:
        normalized: str = super().normalize(value)
        if self.strip_trailing_slash:
            normalized = normalized.rstrip("/")
        if normalized:
            _validate_url(normalized)
        return normalized


@dataclass(frozen=True, slots=True)
class SecretStringField(StringField):
    secret: ClassVar[bool] = True


@dataclass(frozen=True, slots=True)
class ContactField(StringField):
    """VAPID contact: a ``mailto:`` address or an https URL (RFC 8292)."""

    def normalize(self, value: Any) -> Any:
        normalized: str = super().normalize(value)
        if normalized.startswith("mailto:") and "@" in normalized[len("mailto:") :]:
            return normalized
        if normalized.startswith("https://") and len(normalized) > len("https://"):
            return normalized
        raise ValueError("must be a mailto: address or an https URL")


@dataclass(frozen=True, slots=True)
class TimezoneField(StringField):
    """IANA timezone name (validated here so the scheduler never sees junk)."""

    def normalize(self, value: Any) -> Any:
        normalized: str = super().normalize(value)
        try:
            ZoneInfo(normalized)
        except ZoneInfoNotFoundError, ValueError:
            raise ValueError("must be an IANA timezone name such as Europe/Berlin") from None
        return normalized


@dataclass(frozen=True, slots=True)
class ListField(SettingField):
    type: ClassVar[FieldType] = "list"

    def normalize(self, value: Any) -> Any:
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

    def coerce_env(self, raw: str) -> Any:
        return [item.strip() for item in raw.split(",") if item.strip()]

    def default_value(self) -> Any:
        return list(self.default)


@dataclass(frozen=True, slots=True)
class SettingGroup:
    """Ordered UI group inside a section (presentational metadata only).

    `keys` partitions the section's fields: every field belongs to exactly
    one group. `advanced` groups start collapsed; `visible_when` pairs a
    sibling field key with the stringified value that makes the group apply
    (the UI collapses it with `note` while the condition is false and
    auto-opens it when true). The registry never hides a field on the wire:
    the API still returns every field, and the UI keeps the panel mounted.
    """

    id: str
    title: str
    description: str = ""
    keys: tuple[str, ...] = ()
    advanced: bool = False
    visible_when: tuple[tuple[str, str], ...] = ()
    note: str = ""


def _validate_condition_value(
    section_id: str,
    group_id: str,
    condition_field: SettingField,
    expected: str,
) -> None:
    """Reject a ``visible_when`` value the condition field can never equal.

    The UI compares the stringified live value with the expected string, so a
    typo (``"True"`` for a boolean, an unknown enum member, a non-integer for
    an integer field) would import fine and silently keep the group collapsed
    forever.
    """
    if isinstance(condition_field, BooleanField):
        if expected not in {"true", "false"}:
            raise ValueError(
                f"section {section_id}: group {group_id} condition on boolean field "
                f"{condition_field.key} must be 'true' or 'false', got {expected!r}"
            )
        return
    if isinstance(condition_field, EnumField):
        options = condition_field.options or ()
        if expected not in options:
            raise ValueError(
                f"section {section_id}: group {group_id} condition on enum field "
                f"{condition_field.key} must be one of: {', '.join(options)}"
            )
        return
    if isinstance(condition_field, IntegerField):
        try:
            number = int(expected)
        except ValueError:
            raise ValueError(
                f"section {section_id}: group {group_id} condition on integer field "
                f"{condition_field.key} must be an integer"
            ) from None
        if condition_field.min is not None and number < condition_field.min:
            raise ValueError(
                f"section {section_id}: group {group_id} condition on integer field "
                f"{condition_field.key} must be at least {condition_field.min}"
            )
        if condition_field.max is not None and number > condition_field.max:
            raise ValueError(
                f"section {section_id}: group {group_id} condition on integer field "
                f"{condition_field.key} must be at most {condition_field.max}"
            )


@dataclass(frozen=True, slots=True)
class SettingSection:
    id: str
    title: str
    description: str
    fields: tuple[SettingField, ...]
    groups: tuple[SettingGroup, ...] = ()

    def __post_init__(self) -> None:
        if not self.groups:
            return
        field_keys = tuple(field.key for field in self.fields)
        known = set(field_keys)
        field_by_key = {field.key: field for field in self.fields}
        group_ids = [group.id for group in self.groups]
        if len(set(group_ids)) != len(group_ids):
            raise ValueError(f"section {self.id}: group ids must be unique")
        grouped: list[str] = []
        for group in self.groups:
            if not group.id:
                raise ValueError(f"section {self.id}: groups need an id")
            if not group.keys:
                raise ValueError(f"section {self.id}: group {group.id} has no fields")
            for key in group.keys:
                if key not in known:
                    raise ValueError(
                        f"section {self.id}: group {group.id} names unknown field {key}"
                    )
                if key in grouped:
                    raise ValueError(f"section {self.id}: field {key} is in more than one group")
                grouped.append(key)
            if group.advanced:
                advanced_keys = set(group.keys)
                secret = next(
                    (
                        field.key
                        for field in self.fields
                        if field.secret and field.key in advanced_keys
                    ),
                    None,
                )
                if secret is not None:
                    raise ValueError(
                        f"section {self.id}: secret field {secret} must not sit behind Advanced"
                    )
            for condition_key, expected in group.visible_when:
                if condition_key not in known:
                    raise ValueError(
                        f"section {self.id}: group {group.id} condition names unknown field "
                        f"{condition_key}"
                    )
                if condition_key in group.keys:
                    raise ValueError(
                        f"section {self.id}: group {group.id} must not depend on its own field "
                        f"{condition_key}"
                    )
                _validate_condition_value(self.id, group.id, field_by_key[condition_key], expected)
        if set(grouped) != known or len(grouped) != len(field_keys):
            missing = sorted(known - set(grouped))
            raise ValueError(f"section {self.id}: fields missing from every group: {missing}")
        self._validate_condition_cycles()

    def _validate_condition_cycles(self) -> None:
        """Reject mutual ``visible_when`` dependencies between groups."""
        owner = {key: group.id for group in self.groups for key in group.keys}
        edges: dict[str, set[str]] = {group.id: set() for group in self.groups}
        for group in self.groups:
            for condition_key, _expected in group.visible_when:
                target = owner.get(condition_key)
                if target is not None:
                    edges[group.id].add(target)
        state: dict[str, int] = {}

        def visit(node: str, trail: tuple[str, ...]) -> None:
            if state.get(node) == 1:
                cycle = " -> ".join((*trail, node))
                raise ValueError(f"section {self.id}: conditional groups form a cycle: {cycle}")
            if state.get(node) == 2:
                return
            state[node] = 1
            for next_node in edges[node]:
                visit(next_node, (*trail, node))
            state[node] = 2

        for group in self.groups:
            visit(group.id, ())


_ETC = "Restart the app process to apply."

_GENERAL_FIELDS = (
    EnumField(
        key="log_level",
        section="general",
        label="Log level",
        description=f"Minimum level for structured application logs. {_ETC}",
        default="info",
        restart_required=True,
        options=("debug", "info", "warning", "error", "critical"),
    ),
    BooleanField(
        key="enable_docs",
        section="general",
        label="Serve API documentation",
        description=(
            "Serve /docs, /redoc and /openapi.json at runtime. The OpenAPI "
            f"spec is always exported at build time for the UI's types. {_ETC}"
        ),
        default=False,
        restart_required=True,
    ),
)

_OIDC_FIELDS = (
    BooleanField(
        key="oidc_enabled",
        section="oidc",
        label="Enable single sign-on",
        description=(
            "Enable the OIDC authorization-code login flow. While disabled "
            "(or incompletely configured) the login and callback endpoints "
            "answer 404 and no issuer is contacted."
        ),
        default=False,
    ),
    UrlField(
        key="oidc_issuer_url",
        section="oidc",
        label="Issuer URL",
        description=(
            "Issuer base URL. Discovery is fetched from "
            "<issuer>/.well-known/openid-configuration and its issuer must match."
        ),
        default="",
        strip_trailing_slash=True,
    ),
    StringField(
        key="oidc_client_id",
        section="oidc",
        label="Client ID",
        description="Pre-registered OIDC client id for Dispatch at the issuer.",
        default="",
    ),
    SecretStringField(
        key="oidc_client_secret",
        section="oidc",
        label="Client secret",
        description=(
            "Confidential-client secret. Write-only: stored encrypted and never "
            "returned. Omit or send an empty string to keep, a non-empty string "
            "to replace, or null to clear."
        ),
        default="",
    ),
    UrlField(
        key="oidc_redirect_uri",
        section="oidc",
        label="Redirect URI",
        description=(
            "Exact callback URL registered with the issuer; never derived from request headers."
        ),
        default="",
    ),
)

_NETWORK_FIELDS = (
    ListField(
        key="trusted_proxies",
        section="network",
        label="Trusted proxies",
        description=(
            "Reverse proxy addresses/CIDRs whose X-Forwarded-* headers are "
            "believed for request-time client IP and cookie decisions. Empty "
            "trusts nobody."
        ),
        default=[],
    ),
    BooleanField(
        key="cookie_secure",
        section="network",
        label="Secure cookies",
        description=(
            "Mark session and CSRF cookies Secure. HTTPS requests and trusted "
            "proxies forwarding https also enable Secure automatically."
        ),
        default=False,
    ),
)

_ATTACHMENT_FIELDS = (
    IntegerField(
        key="attachment_max_bytes",
        section="attachments",
        label="Maximum upload size (bytes)",
        description="Largest single attachment upload accepted.",
        default=25 * 1024 * 1024,
        min=1,
    ),
)

_CUSTOM_FIELD_FIELDS = (
    IntegerField(
        key="custom_fields_per_project_limit",
        section="custom_fields",
        label="Custom fields per project",
        description=(
            "Soft cap on enabled custom fields in one project. Raising it is a "
            "settings change, not a migration; existing enablement above the cap is kept."
        ),
        default=100,
        min=1,
        max=1000,
    ),
)

_RETENTION_FIELDS = (
    BooleanField(
        key="retention_enabled",
        section="retention",
        label="Enable retention sweeps",
        description=f"Sweep aged activity/inbox rows and expired sessions. {_ETC}",
        default=True,
        restart_required=True,
    ),
    IntegerField(
        key="retention_activity_days",
        section="retention",
        label="Activity retention (days)",
        description=(
            "Age in days after which activity/inbox rows are swept; 0 retains "
            f"activity forever. {_ETC}"
        ),
        default=90,
        restart_required=True,
        min=0,
    ),
    IntegerField(
        key="retention_interval_seconds",
        section="retention",
        label="Sweep interval (seconds)",
        description=f"Seconds between retention ticks. {_ETC}",
        default=900,
        restart_required=True,
        min=1,
    ),
    IntegerField(
        key="retention_batch_size",
        section="retention",
        label="Batch size",
        description=f"Rows deleted per transaction. {_ETC}",
        default=500,
        restart_required=True,
        min=1,
    ),
    IntegerField(
        key="retention_max_per_run",
        section="retention",
        label="Maximum rows per tick",
        description=f"Primary rows deleted per table per tick. {_ETC}",
        default=5000,
        restart_required=True,
        min=1,
    ),
    IntegerField(
        key="retention_webhook_delivery_days",
        section="retention",
        label="Webhook delivery retention (days)",
        description=(
            "Age in days after which finished webhook deliveries "
            "(succeeded/dead letter) are swept; 0 keeps them forever. "
            f"Pending deliveries are never pruned. {_ETC}"
        ),
        default=30,
        restart_required=True,
        min=0,
    ),
    IntegerField(
        key="retention_webhook_delivery_max_per_subscription",
        section="retention",
        label="Webhook deliveries kept per subscription",
        description=(
            "Size cap: only the newest finished deliveries per subscription are "
            f"kept; 0 disables the cap. {_ETC}"
        ),
        default=1000,
        restart_required=True,
        min=0,
    ),
)

_SCHEDULER_FIELDS = (
    BooleanField(
        key="scheduler_enabled",
        section="scheduler",
        label="Enable scheduler",
        description=(
            "Run the in-process scheduler loop that materialises reminder jobs "
            f"and retries failures. {_ETC}"
        ),
        default=True,
        restart_required=True,
    ),
    IntegerField(
        key="scheduler_interval_seconds",
        section="scheduler",
        label="Tick interval (seconds)",
        description=f"Seconds between scheduler passes. {_ETC}",
        default=15,
        restart_required=True,
        min=1,
    ),
    IntegerField(
        key="scheduler_batch_size",
        section="scheduler",
        label="Jobs per tick",
        description=f"Maximum jobs executed in one scheduler pass. {_ETC}",
        default=50,
        restart_required=True,
        min=1,
    ),
    IntegerField(
        key="scheduler_max_attempts",
        section="scheduler",
        label="Maximum attempts",
        description=(
            f"Attempts before a failing job is parked as a dead letter for admin inspection. {_ETC}"
        ),
        default=5,
        restart_required=True,
        min=1,
    ),
    IntegerField(
        key="reminder_due_soon_minutes",
        section="scheduler",
        label="Due-soon lead (minutes)",
        description=(
            "Default lead before a due date for the due-soon inbox reminder; "
            "0 disables it. A task can override or disable it. Due dates are "
            "calendar dates, so the lead rounds up to whole days. "
            f"{_ETC}"
        ),
        default=1440,
        restart_required=True,
        min=0,
        max=10080,
    ),
    BooleanField(
        key="reminder_overdue_enabled",
        section="scheduler",
        label="Overdue reminders",
        description=f"Send an overdue inbox reminder for unfinished tasks. {_ETC}",
        default=True,
        restart_required=True,
    ),
    TimezoneField(
        key="reminder_timezone",
        section="scheduler",
        label="Reminder timezone",
        description=(f"IANA timezone whose local day decides due-soon/overdue boundaries. {_ETC}"),
        default="UTC",
        restart_required=True,
    ),
)

_EMAIL_FIELDS = (
    BooleanField(
        key="email_enabled",
        section="email",
        label="Enable email",
        description=(
            "Send notification, digest, password-reset and invitation email through "
            "the SMTP server below. While disabled nothing is sent and queued mail "
            "stays pending."
        ),
        default=False,
    ),
    StringField(
        key="smtp_host",
        section="email",
        label="SMTP host",
        description="Hostname of the SMTP relay (empty disables sending).",
        default="",
    ),
    IntegerField(
        key="smtp_port",
        section="email",
        label="SMTP port",
        description="Relay port: 587 for STARTTLS, 465 for implicit TLS, 25 for plain.",
        default=587,
        min=1,
        max=65535,
    ),
    EnumField(
        key="smtp_security",
        section="email",
        label="Transport security",
        description=(
            "starttls upgrades a plain connection, ssl connects with implicit TLS, "
            "none is unencrypted (only for a trusted local relay)."
        ),
        default="starttls",
        options=("starttls", "ssl", "none"),
    ),
    StringField(
        key="smtp_username",
        section="email",
        label="SMTP username",
        description="Relay login name; leave empty for an unauthenticated relay.",
        default="",
    ),
    SecretStringField(
        key="smtp_password",
        section="email",
        label="SMTP password",
        description=(
            "Relay password. Write-only: stored encrypted and never returned. Omit "
            "or send an empty string to keep, a non-empty string to replace, or null "
            "to clear."
        ),
        default="",
    ),
    StringField(
        key="smtp_from_address",
        section="email",
        label="From address",
        description="Envelope/header sender address for every outbound message.",
        default="dispatch@localhost",
    ),
    StringField(
        key="smtp_from_name",
        section="email",
        label="From name",
        description="Display name paired with the from address.",
        default="Dispatch",
    ),
    IntegerField(
        key="smtp_timeout_seconds",
        section="email",
        label="SMTP timeout (seconds)",
        description="Network timeout for one SMTP conversation.",
        default=15,
        min=1,
        max=120,
    ),
    UrlField(
        key="public_base_url",
        section="email",
        label="Public base URL",
        description=(
            "Absolute base URL used for links in email (inbox, password reset, "
            "invitation, unsubscribe). Set it to the URL users reach Dispatch at."
        ),
        default="http://localhost:8000",
        strip_trailing_slash=True,
    ),
)

_PUSH_FIELDS = (
    BooleanField(
        key="web_push_enabled",
        section="push",
        label="Enable web push",
        description=(
            "Send background push notifications to subscribed browsers and "
            "installed PWAs. Requires both VAPID keys below; nothing is sent "
            "while disabled."
        ),
        default=False,
    ),
    StringField(
        key="web_push_vapid_public_key",
        section="push",
        label="VAPID public key",
        description=(
            "Base64url uncompressed P-256 public key. It is served to the browser as "
            "the applicationServerKey; generate a pair with "
            "`python -m app.cli generate-vapid-keys`."
        ),
        default="",
    ),
    SecretStringField(
        key="web_push_vapid_private_key",
        section="push",
        label="VAPID private key",
        description=(
            "Base64url 32-byte P-256 private key that signs the VAPID JWT. Write-only: "
            "stored encrypted and never returned. Omit or send an empty string to keep, "
            "a non-empty string to replace, or null to clear."
        ),
        default="",
    ),
    ContactField(
        key="web_push_subject",
        section="push",
        label="VAPID contact",
        description=(
            "Contact for the push service operator, as a mailto: address or an https URL."
        ),
        default="mailto:admin@localhost",
    ),
    IntegerField(
        key="web_push_ttl_seconds",
        section="push",
        label="Message TTL (seconds)",
        description=(
            "How long the push service may hold an undelivered message; 0 means "
            "deliver now or drop it."
        ),
        default=86400,
        min=0,
        max=2419200,
    ),
    IntegerField(
        key="web_push_timeout_seconds",
        section="push",
        label="Delivery timeout (seconds)",
        description="Network timeout for one push-service request.",
        default=10,
        min=1,
        max=120,
    ),
)

_SECURITY_FIELDS = (
    EnumField(
        key="mfa_enforcement",
        section="security",
        label="MFA enforcement",
        description=(
            "Who must use TOTP multi-factor authentication: off leaves enrollment "
            "optional, admins requires it of instance administrators, all requires "
            "it of every user. Users outside the policy can still enroll voluntarily. "
            "A non-off value requires DISPATCH_SETTINGS_KEY so users can enroll."
        ),
        default="off",
        options=("off", "admins", "all"),
    ),
    IntegerField(
        key="mfa_grace_days",
        section="security",
        label="MFA grace period (days)",
        description=(
            "Days after a user's first login under an enforcement policy before an "
            "unenrolled session is restricted to MFA setup; 0 restricts immediately."
        ),
        default=7,
        min=0,
        max=90,
    ),
    StringField(
        key="mfa_issuer",
        section="security",
        label="Authenticator issuer",
        description="Issuer name shown by authenticator apps for Dispatch accounts.",
        default="Dispatch",
    ),
    IntegerField(
        key="security_retention_days",
        section="security",
        label="Security audit retention (days)",
        description=(
            f"Age in days after which security audit events are swept; 0 keeps them forever. {_ETC}"
        ),
        default=365,
        restart_required=True,
        min=0,
    ),
    IntegerField(
        key="security_export_max_rows",
        section="security",
        label="Audit export row cap",
        description="Maximum rows one CSV/NDJSON security audit export may contain.",
        default=50000,
        min=1,
        max=500000,
    ),
)

SECTIONS: tuple[SettingSection, ...] = (
    SettingSection(
        id="general",
        title="General",
        description="Runtime logging and documentation controls.",
        fields=_GENERAL_FIELDS,
        groups=(
            SettingGroup(
                id="runtime",
                title="Runtime",
                description="Logging verbosity and whether the API docs are served.",
                keys=("log_level", "enable_docs"),
            ),
        ),
    ),
    SettingSection(
        id="oidc",
        title="Single sign-on",
        description=(
            "Optional OpenID Connect single sign-on. Disabled or incomplete "
            "configuration fails closed."
        ),
        fields=_OIDC_FIELDS,
        groups=(
            SettingGroup(
                id="sso",
                title="Single sign-on",
                description="Turn the OIDC authorization-code login flow on or off.",
                keys=("oidc_enabled",),
            ),
            SettingGroup(
                id="provider",
                title="Identity provider",
                description="Issuer, client registration and the exact callback URL.",
                keys=("oidc_issuer_url", "oidc_client_id", "oidc_redirect_uri"),
                visible_when=(("oidc_enabled", "true"),),
                note="Used when single sign-on is enabled.",
            ),
            SettingGroup(
                id="client-secret",
                title="Client credentials",
                description="Write-only confidential-client secret; saved with the form.",
                keys=("oidc_client_secret",),
            ),
        ),
    ),
    SettingSection(
        id="network",
        title="Network and cookies",
        description="Request-time proxy trust and secure-cookie posture.",
        fields=_NETWORK_FIELDS,
        groups=(
            SettingGroup(
                id="proxy",
                title="Proxy trust",
                description="Which reverse proxies may speak for the client address.",
                keys=("trusted_proxies",),
            ),
            SettingGroup(
                id="cookies",
                title="Cookies",
                description="Secure-cookie posture for sessions and CSRF.",
                keys=("cookie_secure",),
            ),
        ),
    ),
    SettingSection(
        id="attachments",
        title="Attachments",
        description="Attachment upload limits.",
        fields=_ATTACHMENT_FIELDS,
        groups=(
            SettingGroup(
                id="uploads",
                title="Uploads",
                description="Largest single attachment accepted.",
                keys=("attachment_max_bytes",),
            ),
        ),
    ),
    SettingSection(
        id="custom_fields",
        title="Custom fields",
        description="Limits for workspace custom-field definitions and project enablement.",
        fields=_CUSTOM_FIELD_FIELDS,
        groups=(
            SettingGroup(
                id="limits",
                title="Limits",
                description="Soft cap on enabled custom fields per project.",
                keys=("custom_fields_per_project_limit",),
            ),
        ),
    ),
    SettingSection(
        id="retention",
        title="Retention",
        description="Finite-retention sweep scheduling and bounds.",
        fields=_RETENTION_FIELDS,
        groups=(
            SettingGroup(
                id="policy",
                title="Retention policy",
                description="What is swept and how long activity and deliveries are kept.",
                keys=(
                    "retention_enabled",
                    "retention_activity_days",
                    "retention_webhook_delivery_days",
                    "retention_webhook_delivery_max_per_subscription",
                ),
            ),
            SettingGroup(
                id="sweep",
                title="Sweep tuning",
                description=(
                    "Tick cadence and per-transaction work bounds. The defaults fit most "
                    "deployments."
                ),
                keys=(
                    "retention_interval_seconds",
                    "retention_batch_size",
                    "retention_max_per_run",
                ),
                advanced=True,
            ),
        ),
    ),
    SettingSection(
        id="scheduler",
        title="Scheduler and reminders",
        description=("Background job loop bounds and the due-soon/overdue reminder policy."),
        fields=_SCHEDULER_FIELDS,
        groups=(
            SettingGroup(
                id="loop",
                title="Scheduler",
                description="Run the in-process reminder job loop.",
                keys=("scheduler_enabled",),
            ),
            SettingGroup(
                id="reminders",
                title="Reminders",
                description="Due-soon and overdue inbox reminders and their timezone.",
                keys=(
                    "reminder_due_soon_minutes",
                    "reminder_overdue_enabled",
                    "reminder_timezone",
                ),
            ),
            SettingGroup(
                id="tuning",
                title="Scheduler tuning",
                description="Pass cadence, batch size and retry budget.",
                keys=(
                    "scheduler_interval_seconds",
                    "scheduler_batch_size",
                    "scheduler_max_attempts",
                ),
                advanced=True,
            ),
        ),
    ),
    SettingSection(
        id="security",
        title="Security",
        description=(
            "Multi-factor authentication policy, the security audit log and session posture."
        ),
        fields=_SECURITY_FIELDS,
        groups=(
            SettingGroup(
                id="mfa",
                title="Multi-factor authentication",
                description="Enforcement policy, grace period and authenticator issuer.",
                keys=("mfa_enforcement", "mfa_grace_days", "mfa_issuer"),
            ),
            SettingGroup(
                id="audit",
                title="Security audit",
                description="Audit retention and the per-export row cap.",
                keys=("security_retention_days", "security_export_max_rows"),
            ),
        ),
    ),
    SettingSection(
        id="email",
        title="Email",
        description=(
            "Outbound SMTP transport for notifications, digests, password resets and "
            "invitations. The password is encrypted at rest and write-only."
        ),
        fields=_EMAIL_FIELDS,
        groups=(
            SettingGroup(
                id="delivery",
                title="SMTP delivery",
                description="Enable email and point it at the relay.",
                keys=("email_enabled", "smtp_host", "smtp_port", "smtp_security"),
            ),
            SettingGroup(
                id="credentials",
                title="Credentials",
                description="Relay login and the write-only password saved with the form.",
                keys=("smtp_username", "smtp_password"),
            ),
            SettingGroup(
                id="sender",
                title="Sender and links",
                description="From identity and the public base URL used in email links.",
                keys=("smtp_from_address", "smtp_from_name", "public_base_url"),
            ),
            SettingGroup(
                id="tuning",
                title="Delivery tuning",
                description="Network timeout for one SMTP conversation.",
                keys=("smtp_timeout_seconds",),
                advanced=True,
            ),
        ),
    ),
    SettingSection(
        id="push",
        title="Web push",
        description=(
            "Background push notifications for the installable PWA via the Web Push "
            "protocol with VAPID. The private key is encrypted at rest and write-only."
        ),
        fields=_PUSH_FIELDS,
        groups=(
            SettingGroup(
                id="delivery",
                title="Push delivery",
                description="Turn web push on and set who the push service may contact.",
                keys=("web_push_enabled", "web_push_subject", "web_push_ttl_seconds"),
            ),
            SettingGroup(
                id="keys",
                title="VAPID keys",
                description=(
                    "The application-server key pair browsers pin their subscription to. "
                    "Generate one with `python -m app.cli generate-vapid-keys`."
                ),
                keys=("web_push_vapid_public_key", "web_push_vapid_private_key"),
                visible_when=(("web_push_enabled", "true"),),
                note="Used when web push is enabled.",
            ),
            SettingGroup(
                id="tuning",
                title="Delivery tuning",
                description="Network timeout for one push-service request.",
                keys=("web_push_timeout_seconds",),
                advanced=True,
            ),
        ),
    ),
)

FIELDS: tuple[SettingField, ...] = tuple(field for section in SECTIONS for field in section.fields)

FIELD_BY_KEY: dict[str, SettingField] = {field.key: field for field in FIELDS}

#: UI group for every field; SettingSection validates that the groups
#: partition each section's fields exactly.
GROUP_BY_KEY: dict[str, SettingGroup] = {
    key: group for section in SECTIONS for group in section.groups for key in group.keys
}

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


def default_runtime_values() -> dict[str, Any]:
    return {field.key: field.default_value() for field in FIELDS if not field.secret}
