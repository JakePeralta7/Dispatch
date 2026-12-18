"""Parity ratchet: the runtime settings registry, Settings and env isolation.

Every expectation here derives from one of the two declarations (the
`SettingField` registry or the `Settings` model), never from a copied literal,
so drift on either side fails a test instead of silently diverging the UI
metadata from the request-time contract.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal, cast, get_args, get_origin

import pytest
from pydantic import SecretStr

import app.config as config
from app.config import LEGACY_RUNTIME_ENV_NAMES, RUNTIME_SETTING_KEYS, Settings
from app.services.settings_registry import (
    FIELD_BY_KEY,
    FIELDS,
    NON_SECRET_KEYS,
    READ_ONLY_SETTING_KEYS,
    SECRET_KEYS,
    SECTIONS,
    coerce_legacy_env_value,
    default_runtime_values,
    default_value,
    normalize_value,
)

#: Deployment keys the backup CLI reads straight from the environment; they are
#: read-only settings keys but deliberately not `Settings` fields.
_CLI_ONLY_DEPLOYMENT_KEYS = frozenset({"backup_dir", "pg_dump_bin"})

_CONSTRAINT_ATTRS = ("ge", "gt", "le", "lt")


def _settings_raw_default(key: str) -> Any:
    info = Settings.model_fields[key]
    # pydantic types default_factory as a zero- or one-argument callable; every
    # Settings factory is zero-argument, so narrow to that shape.
    factory = cast("Callable[[], Any] | None", info.default_factory)
    return factory() if factory is not None else info.default


def _settings_default(key: str) -> object:
    value = _settings_raw_default(key)
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, list):
        return list(value)
    return value


def test_registry_keys_are_the_runtime_keys() -> None:
    assert frozenset(field.key for field in FIELDS) == frozenset(RUNTIME_SETTING_KEYS)


def test_runtime_keys_are_settings_fields() -> None:
    for key in RUNTIME_SETTING_KEYS:
        assert key in Settings.model_fields, key


def test_registry_indexes_are_consistent() -> None:
    keys = [field.key for field in FIELDS]
    assert len(FIELD_BY_KEY) == len(FIELDS)
    assert len(set(keys)) == len(keys)
    assert set(FIELD_BY_KEY) == set(keys)

    assert SECRET_KEYS == tuple(field.key for field in FIELDS if field.secret)
    assert NON_SECRET_KEYS == tuple(field.key for field in FIELDS if not field.secret)
    assert set(SECRET_KEYS).isdisjoint(NON_SECRET_KEYS)
    assert set(SECRET_KEYS) | set(NON_SECRET_KEYS) == set(keys)

    runtime_keys = frozenset(RUNTIME_SETTING_KEYS)
    assert READ_ONLY_SETTING_KEYS.isdisjoint(runtime_keys)
    configured_keys = {f"{key}_configured" for key in SECRET_KEYS}
    assert configured_keys <= READ_ONLY_SETTING_KEYS
    for key in READ_ONLY_SETTING_KEYS - configured_keys:
        assert key in Settings.model_fields or key in _CLI_ONLY_DEPLOYMENT_KEYS, key


def test_sections_cover_every_field_once() -> None:
    section_ids = [section.id for section in SECTIONS]
    assert len(set(section_ids)) == len(section_ids)

    flattened = [field for section in SECTIONS for field in section.fields]
    assert flattened == list(FIELDS)
    assert len({field.key for field in flattened}) == len(flattened)
    for section in SECTIONS:
        for field in section.fields:
            assert field.section == section.id, field.key


def test_registry_defaults_match_settings_defaults() -> None:
    for field in FIELDS:
        if field.secret:
            assert default_value(field) == ""
            raw = _settings_raw_default(field.key)
            assert isinstance(raw, SecretStr)
            assert raw.get_secret_value() == ""
            continue
        assert default_value(field) == _settings_default(field.key), field.key


def test_default_runtime_values_match_settings() -> None:
    assert default_runtime_values() == {key: _settings_default(key) for key in NON_SECRET_KEYS}


def test_registry_defaults_are_valid_and_normalized() -> None:
    for field in FIELDS:
        if field.secret:
            continue
        default = default_value(field)
        assert normalize_value(field, default) == default, field.key


def test_legacy_env_coercion_round_trips_every_default() -> None:
    for field in FIELDS:
        if field.secret:
            continue
        default = default_value(field)
        raw = ",".join(default) if isinstance(default, list) else str(default)
        coerced = coerce_legacy_env_value(field, raw)
        assert normalize_value(field, coerced) == default, field.key


def test_field_types_match_settings_annotations() -> None:
    for field in FIELDS:
        annotation: Any = Settings.model_fields[field.key].annotation
        if getattr(annotation, "__metadata__", None):
            annotation = annotation.__origin__
        if field.secret:
            assert annotation is SecretStr, field.key
        elif field.type == "boolean":
            assert annotation is bool, field.key
        elif field.type == "integer":
            assert annotation is int, field.key
        elif field.type == "string":
            assert annotation is str, field.key
        elif field.type == "list":
            assert get_origin(annotation) is list, field.key
            assert get_args(annotation) == (str,), field.key
        elif field.type == "enum":
            assert get_origin(annotation) is Literal, field.key
            assert get_args(annotation) == field.options, field.key
        else:  # pragma: no cover - FieldType is a closed Literal
            raise AssertionError(f"unhandled field type {field.type!r} for {field.key}")


def test_registry_bounds_match_settings_constraints() -> None:
    for field in FIELDS:
        actual = {
            name: getattr(metadata, name)
            for metadata in Settings.model_fields[field.key].metadata
            for name in _CONSTRAINT_ATTRS
            if hasattr(metadata, name)
        }
        expected: dict[str, int] = {}
        if field.min is not None:
            expected["ge"] = field.min
        if field.max is not None:
            expected["le"] = field.max
        assert actual == expected, field.key


def test_runtime_env_vars_are_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in RUNTIME_SETTING_KEYS:
        monkeypatch.setenv(f"DISPATCH_{key.upper()}", "sentinel")
        monkeypatch.setenv(key.upper(), "sentinel")

    settings = Settings()
    for key in RUNTIME_SETTING_KEYS:
        value = getattr(settings, key)
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        assert value == _settings_default(key), key


def test_conftest_env_isolation_covers_runtime_keys() -> None:
    from tests.conftest import _SETTINGS_ENV_KEYS

    assert LEGACY_RUNTIME_ENV_NAMES <= set(_SETTINGS_ENV_KEYS)


def test_config_module_has_no_settings_instance() -> None:
    assert "settings" not in vars(config)
