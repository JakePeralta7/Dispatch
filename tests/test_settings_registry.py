"""Pure characterization matrix for the runtime settings registry.

Synchronous and database-free: pins the normalize/coerce_env/default
behavior of every field type, the key-specific URL rules, the legacy env
coercions and the metadata snapshot, so the SettingField refactor stays
behavior-preserving. The only seam that changes across that refactor is
the helper block below.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_args

import pytest

from app.services.settings_registry import (
    FIELD_BY_KEY,
    FIELDS,
    GROUP_BY_KEY,
    READ_ONLY_SETTING_KEYS,
    SECRET_KEYS,
    SECTIONS,
    BooleanField,
    EnumField,
    FieldType,
    IntegerField,
    SettingField,
    SettingGroup,
    SettingSection,
    default_runtime_values,
)

# --- helper seam ---------------------------------------------------------------


def _normalize(field: SettingField, value: Any) -> Any:
    return field.normalize(value)


def _coerce_env(field: SettingField, raw: str) -> Any:
    return field.coerce_env(raw)


def _default(field: SettingField) -> Any:
    return field.default_value()


def _synthetic_integer(maximum: int) -> SettingField:
    return IntegerField(
        key="synthetic_integer",
        section="general",
        label="Synthetic integer",
        description="",
        default=0,
        max=maximum,
    )


def _normalize_error(field: SettingField, value: Any) -> str:
    with pytest.raises(ValueError) as info:
        _normalize(field, value)
    return str(info.value)


def _coerce_error(field: SettingField, raw: str) -> str:
    with pytest.raises(ValueError) as info:
        _coerce_env(field, raw)
    return str(info.value)


# --- normalize: per-type behavior ---------------------------------------------


@pytest.mark.parametrize("value", [True, False])
def test_boolean_normalize_accepts_real_bools(value: bool) -> None:
    assert _normalize(FIELD_BY_KEY["enable_docs"], value) is value


@pytest.mark.parametrize("value", [1, 0, "true", None])
def test_boolean_normalize_rejects_everything_else(value: Any) -> None:
    assert _normalize_error(FIELD_BY_KEY["enable_docs"], value) == "must be a boolean"


def test_integer_normalize_bounds_and_types() -> None:
    field = FIELD_BY_KEY["attachment_max_bytes"]
    assert _normalize(field, 1) == 1
    assert _normalize(field, 25 * 1024 * 1024) == 25 * 1024 * 1024
    assert _normalize_error(field, 0) == "must be at least 1"
    assert _normalize_error(field, True) == "must be an integer"
    assert _normalize_error(field, "5") == "must be an integer"
    assert _normalize(FIELD_BY_KEY["retention_activity_days"], 0) == 0
    assert _normalize_error(_synthetic_integer(maximum=10), 11) == "must be at most 10"


def test_enum_normalize_strips_lowercases_and_checks_options() -> None:
    field = FIELD_BY_KEY["log_level"]
    assert _normalize(field, " DEBUG ") == "debug"
    assert _normalize(field, "Warning") == "warning"
    assert (
        _normalize_error(field, "verbose")
        == "must be one of: debug, info, warning, error, critical"
    )
    assert _normalize_error(field, 1) == "must be a string"


def test_string_normalize_strips() -> None:
    field = FIELD_BY_KEY["oidc_client_id"]
    assert _normalize(field, " x ") == "x"
    assert _normalize_error(field, 1) == "must be a string"


def test_url_string_normalize_declares_key_specific_rules() -> None:
    issuer = FIELD_BY_KEY["oidc_issuer_url"]
    redirect = FIELD_BY_KEY["oidc_redirect_uri"]
    assert _normalize(issuer, " https://issuer.example.test/ ") == "https://issuer.example.test"
    assert (
        _normalize(issuer, "https://issuer.example.test/base/")
        == "https://issuer.example.test/base"
    )
    assert _normalize(redirect, "https://app.example.test/cb/") == "https://app.example.test/cb/"
    assert _normalize_error(redirect, "not-a-url") == "must be an absolute http(s) URL"
    assert (
        _normalize_error(issuer, "ftp://issuer.example.test") == "must be an absolute http(s) URL"
    )
    assert _normalize(issuer, "") == ""


def test_list_normalize_strips_drops_empties_and_keeps_order() -> None:
    field = FIELD_BY_KEY["trusted_proxies"]
    assert _normalize(field, [" a ", "", "b "]) == ["a", "b"]
    assert _normalize(field, []) == []
    assert _normalize_error(field, "a") == "must be a list of strings"
    assert _normalize_error(field, [1]) == "must be a list of strings"


def test_secret_string_normalizes_for_storage_but_env_is_raw() -> None:
    field = FIELD_BY_KEY["oidc_client_secret"]
    assert _normalize(field, " s ") == "s"
    assert _coerce_env(field, " s ") == " s "


# --- legacy env coercion -------------------------------------------------------


@pytest.mark.parametrize("raw", ["1", "true", "T", " yes ", "Y", "ON"])
def test_boolean_env_accepts_true_spellings(raw: str) -> None:
    assert _coerce_env(FIELD_BY_KEY["enable_docs"], raw) is True


@pytest.mark.parametrize("raw", ["0", "false", "F", " no ", "N", "off"])
def test_boolean_env_accepts_false_spellings(raw: str) -> None:
    assert _coerce_env(FIELD_BY_KEY["enable_docs"], raw) is False


@pytest.mark.parametrize("raw", ["maybe", ""])
def test_boolean_env_rejects_unknown_spellings(raw: str) -> None:
    assert _coerce_error(FIELD_BY_KEY["enable_docs"], raw) == "must be a boolean"


def test_integer_env_coerces_and_reports() -> None:
    field = FIELD_BY_KEY["attachment_max_bytes"]
    assert _coerce_env(field, " 42 ") == 42
    assert _coerce_error(field, "x") == "must be an integer"


def test_list_env_splits_on_commas() -> None:
    field = FIELD_BY_KEY["trusted_proxies"]
    assert _coerce_env(field, " a, b ,, c ") == ["a", "b", "c"]
    assert _coerce_env(field, "") == []


def test_string_and_enum_env_pass_through_raw() -> None:
    assert _coerce_env(FIELD_BY_KEY["oidc_client_id"], " x ") == " x "
    assert _coerce_env(FIELD_BY_KEY["log_level"], " DEBUG ") == " DEBUG "


# --- metadata snapshot ---------------------------------------------------------


def test_section_and_field_metadata_snapshot() -> None:
    assert tuple(section.id for section in SECTIONS) == (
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
    )
    assert tuple(field.key for field in FIELDS) == (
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
        "retention_webhook_delivery_days",
        "retention_webhook_delivery_max_per_subscription",
        "scheduler_enabled",
        "scheduler_interval_seconds",
        "scheduler_batch_size",
        "scheduler_max_attempts",
        "reminder_due_soon_minutes",
        "reminder_overdue_enabled",
        "reminder_timezone",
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
    assert {field.key: field.type for field in FIELDS} == {
        "log_level": "enum",
        "enable_docs": "boolean",
        "oidc_enabled": "boolean",
        "oidc_issuer_url": "string",
        "oidc_client_id": "string",
        "oidc_client_secret": "string",
        "oidc_redirect_uri": "string",
        "trusted_proxies": "list",
        "cookie_secure": "boolean",
        "attachment_max_bytes": "integer",
        "custom_fields_per_project_limit": "integer",
        "retention_enabled": "boolean",
        "retention_activity_days": "integer",
        "retention_interval_seconds": "integer",
        "retention_batch_size": "integer",
        "retention_max_per_run": "integer",
        "scheduler_enabled": "boolean",
        "scheduler_interval_seconds": "integer",
        "scheduler_batch_size": "integer",
        "scheduler_max_attempts": "integer",
        "reminder_due_soon_minutes": "integer",
        "reminder_overdue_enabled": "boolean",
        "reminder_timezone": "string",
        "retention_webhook_delivery_days": "integer",
        "retention_webhook_delivery_max_per_subscription": "integer",
        "mfa_enforcement": "enum",
        "mfa_grace_days": "integer",
        "mfa_issuer": "string",
        "security_retention_days": "integer",
        "security_export_max_rows": "integer",
        "email_enabled": "boolean",
        "smtp_host": "string",
        "smtp_port": "integer",
        "smtp_security": "enum",
        "smtp_username": "string",
        "smtp_password": "string",
        "smtp_from_address": "string",
        "smtp_from_name": "string",
        "smtp_timeout_seconds": "integer",
        "public_base_url": "string",
        "web_push_enabled": "boolean",
        "web_push_vapid_public_key": "string",
        "web_push_vapid_private_key": "string",
        "web_push_subject": "string",
        "web_push_ttl_seconds": "integer",
        "web_push_timeout_seconds": "integer",
    }
    assert SECRET_KEYS == ("oidc_client_secret", "smtp_password", "web_push_vapid_private_key")
    assert sorted(READ_ONLY_SETTING_KEYS) == [
        "attachment_dir",
        "backup_dir",
        "bind_host",
        "bind_port",
        "database_url",
        "db_max_overflow",
        "db_pool_recycle_seconds",
        "db_pool_size",
        "db_pool_timeout_seconds",
        "db_statement_timeout_ms",
        "event_bus",
        "oidc_client_secret_configured",
        "pg_dump_bin",
        "settings_key",
        "smtp_password_configured",
        "storage_backend",
        "web_push_vapid_private_key_configured",
    ]
    assert set(FIELD_BY_KEY) == {field.key for field in FIELDS}
    assert len(FIELD_BY_KEY) == len(FIELDS)


# --- defaults ------------------------------------------------------------------


@pytest.mark.parametrize("field", FIELDS, ids=lambda field: field.key)
def test_every_default_normalizes_cleanly(field: SettingField) -> None:
    assert _normalize(field, _default(field)) == _default(field)


def test_list_defaults_are_fresh_copies() -> None:
    field = FIELD_BY_KEY["trusted_proxies"]
    first = _default(field)
    second = _default(field)
    assert first == second == []
    assert first is not second
    runtime = default_runtime_values()
    again = default_runtime_values()
    assert runtime["trusted_proxies"] is not again["trusted_proxies"]


# --- ratchets: field classes own behavior -------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _source(relative: str) -> str:
    return (_REPO_ROOT / relative).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "token",
    ["def normalize_value", "def coerce_legacy_env_value", "field.type ==", "self.type =="],
)
def test_registry_keeps_no_type_redispatch(token: str) -> None:
    assert token not in _source("app/services/settings_registry.py")


@pytest.mark.parametrize("token", ["normalize_value(", "coerce_legacy_env_value("])
def test_settings_service_uses_field_methods(token: str) -> None:
    assert token not in _source("app/services/settings.py")


def test_every_field_is_a_concrete_polymorphic_subclass() -> None:
    assert all(type(field) is not SettingField for field in FIELDS)
    assert {field.type for field in FIELDS} == set(get_args(FieldType))
    assert all(type(field).type == field.type for field in FIELDS)


def test_field_metadata_is_validated_at_construction() -> None:
    with pytest.raises(ValueError):
        BooleanField(
            key="synthetic_boolean",
            section="general",
            label="Synthetic boolean",
            description="",
            default=False,
            options=("yes", "no"),
        )
    with pytest.raises(ValueError):
        EnumField(
            key="synthetic_enum",
            section="general",
            label="Synthetic enum",
            description="",
            default="a",
            options=None,
        )
    with pytest.raises(ValueError):
        IntegerField(
            key="synthetic_integer",
            section="general",
            label="Synthetic integer",
            description="",
            default=0,
            min=5,
            max=2,
        )


# --- UI group metadata ---------------------------------------------------------


def test_every_field_belongs_to_exactly_one_group() -> None:
    assert set(GROUP_BY_KEY) == set(FIELD_BY_KEY)
    assert len(GROUP_BY_KEY) == len(FIELDS)
    for section in SECTIONS:
        assert section.groups, section.id
        grouped = [key for group in section.groups for key in group.keys]
        assert len(grouped) == len(set(grouped))
        assert set(grouped) == {field.key for field in section.fields}
        assert [group.id for group in section.groups] == list(
            dict.fromkeys(group.id for group in section.groups)
        )
        for group in section.groups:
            assert group.title and group.description


def test_advanced_and_conditional_groups_stay_safe() -> None:
    for section in SECTIONS:
        for group in section.groups:
            if group.advanced:
                assert not any(FIELD_BY_KEY[key].secret for key in group.keys), group.id
            for condition_key, expected in group.visible_when:
                assert group.note, group.id
                assert condition_key in {field.key for field in section.fields}
                assert condition_key not in group.keys
                assert expected


def test_section_rejects_incomplete_or_duplicate_groups() -> None:
    fields = (
        BooleanField(
            key="synthetic_a",
            section="general",
            label="A",
            description="",
            default=False,
        ),
        BooleanField(
            key="synthetic_b",
            section="general",
            label="B",
            description="",
            default=False,
        ),
    )
    with pytest.raises(ValueError, match="missing from every group"):
        SettingSection(
            id="general",
            title="General",
            description="",
            fields=fields,
            groups=(SettingGroup(id="only-a", title="A", keys=("synthetic_a",)),),
        )
    with pytest.raises(ValueError, match="more than one group"):
        SettingSection(
            id="general",
            title="General",
            description="",
            fields=fields,
            groups=(
                SettingGroup(id="one", title="One", keys=("synthetic_a",)),
                SettingGroup(id="two", title="Two", keys=("synthetic_a", "synthetic_b")),
            ),
        )
    with pytest.raises(ValueError, match="unknown field"):
        SettingSection(
            id="general",
            title="General",
            description="",
            fields=fields,
            groups=(SettingGroup(id="one", title="One", keys=("nope",)),),
        )


def test_section_rejects_condition_values_the_field_can_never_equal() -> None:
    fields = (
        BooleanField(
            key="synthetic_flag",
            section="general",
            label="Flag",
            description="",
            default=False,
        ),
        EnumField(
            key="synthetic_mode",
            section="general",
            label="Mode",
            description="",
            default="a",
            options=("a", "b"),
        ),
        IntegerField(
            key="synthetic_limit",
            section="general",
            label="Limit",
            description="",
            default=5,
            min=1,
            max=10,
        ),
        BooleanField(
            key="synthetic_other_flag",
            section="general",
            label="Other flag",
            description="",
            default=False,
        ),
    )

    def build(condition: tuple[str, str]) -> SettingSection:
        return SettingSection(
            id="general",
            title="General",
            description="",
            fields=fields,
            groups=(
                SettingGroup(
                    id="conditional",
                    title="Conditional",
                    keys=("synthetic_flag",),
                    visible_when=(condition,),
                    note="Conditional note.",
                ),
                SettingGroup(id="mode", title="Mode", keys=("synthetic_mode",)),
                SettingGroup(id="limit", title="Limit", keys=("synthetic_limit",)),
                SettingGroup(id="other", title="Other", keys=("synthetic_other_flag",)),
            ),
        )

    with pytest.raises(ValueError, match="must be 'true' or 'false'"):
        build(("synthetic_other_flag", "True"))
    with pytest.raises(ValueError, match="must be one of: a, b"):
        build(("synthetic_mode", "c"))
    with pytest.raises(ValueError, match="must be an integer"):
        build(("synthetic_limit", "many"))
    with pytest.raises(ValueError, match="must be at least 1"):
        build(("synthetic_limit", "0"))
    with pytest.raises(ValueError, match="must be at most 10"):
        build(("synthetic_limit", "11"))
    # A boolean condition spelled the way the UI stringifies it is accepted.
    assert build(("synthetic_other_flag", "true")).id == "general"


def test_section_rejects_mutual_condition_cycles() -> None:
    fields = (
        BooleanField(
            key="synthetic_flag",
            section="general",
            label="Flag",
            description="",
            default=False,
        ),
        BooleanField(
            key="synthetic_other",
            section="general",
            label="Other",
            description="",
            default=False,
        ),
    )
    with pytest.raises(ValueError, match="conditional groups form a cycle"):
        SettingSection(
            id="general",
            title="General",
            description="",
            fields=fields,
            groups=(
                SettingGroup(
                    id="one",
                    title="One",
                    keys=("synthetic_flag",),
                    visible_when=(("synthetic_other", "true"),),
                    note="One note.",
                ),
                SettingGroup(
                    id="two",
                    title="Two",
                    keys=("synthetic_other",),
                    visible_when=(("synthetic_flag", "true"),),
                    note="Two note.",
                ),
            ),
        )
