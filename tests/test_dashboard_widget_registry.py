"""Dashboard widget registry: built-in parity, metadata and extensibility."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from types import MappingProxyType, SimpleNamespace
from typing import Any, cast

import pytest

from app.errors import AppError
from app.models import DashboardWidget
from app.schemas.dashboards import DashboardFilters, WidgetDataRead
from app.services.dashboard_widget_registry import (
    WIDGET_SPECS,
    DashboardWidgetSpec,
    freeze_widget_registry,
    register_widget_spec,
    temporary_widget_spec,
    thaw_widget_registry,
    unregister_widget_spec,
)
from app.services.dashboards import (
    _default_widget_title,
    _validate_widget_field,
    _widget_data,
    render_widget_csv,
    validate_widget_config,
)
from app.vocabularies import DASHBOARD_WIDGET_KINDS
from tools import generate_ui_metadata


def test_builtin_widget_specs_match_vocabulary() -> None:
    assert tuple(WIDGET_SPECS) == DASHBOARD_WIDGET_KINDS
    for spec in WIDGET_SPECS.values():
        assert spec.label
        assert set(spec.default_config) <= set(spec.config_fields)


async def test_fake_widget_spec_dispatches_all_handlers() -> None:
    calls: list[str] = []

    def validate(raw: dict[str, object] | None) -> dict[str, object]:
        config = dict(raw or {})
        calls.append("validate")
        return {"value": config.get("value", 0)}

    async def validate_references(ctx: Any) -> None:
        calls.append(f"references:{ctx.workspace_id}")

    async def compute(ctx: Any) -> None:
        calls.append("compute")
        ctx.result.total = int(ctx.config.get("value", 0))

    def default_title(config: dict[str, object]) -> str:
        calls.append("title")
        return f"Fake {config.get('value', 0)}"

    def render_csv(widget: WidgetDataRead) -> str:
        calls.append("csv")
        return f"value,{widget.total}\n"

    spec = DashboardWidgetSpec(
        kind="test.fake_widget",
        label="Fake widget",
        config_fields=("value",),
        default_config={"value": 3},
        validate=validate,
        validate_references=validate_references,
        compute=compute,
        default_title=default_title,
        render_csv=render_csv,
    )
    with temporary_widget_spec(spec):
        assert validate_widget_config("test.fake_widget", {"value": 5}) == {"value": 5}
        await _validate_widget_field(
            cast(Any, None), cast(Any, None), 7, "test.fake_widget", {"value": 5}
        )
        assert _default_widget_title("test.fake_widget", {"value": 5}) == "Fake 5"
        widget = DashboardWidget(
            kind="test.fake_widget",
            title="Fake widget",
            config={"value": 5},
        )
        result = await _widget_data(
            cast(Any, None),
            cast(Any, None),
            cast(Any, SimpleNamespace(workspace_id=7)),
            widget,
            cast(Any, None),
            DashboardFilters(),
        )
        assert result.total == 5
        assert result.kind == "test.fake_widget"
        assert render_widget_csv(result) == "value,5\n"
    assert calls == [
        "validate",
        "references:7",
        "title",
        "compute",
        "csv",
    ]
    assert "test.fake_widget" not in WIDGET_SPECS


def test_duplicate_and_unknown_widget_specs() -> None:
    async def compute(ctx: Any) -> None:
        return None

    spec = DashboardWidgetSpec(
        kind="test.duplicate_widget",
        label="Duplicate",
        config_fields=(),
        default_config={},
        validate=lambda raw: dict(raw or {}),
        compute=compute,
        default_title=lambda config: "Duplicate",
        render_csv=lambda widget: "",
    )
    with temporary_widget_spec(spec):
        with pytest.raises(ValueError, match="duplicate dashboard widget spec"):
            register_widget_spec(spec)

    with pytest.raises(AppError) as unsupported:
        validate_widget_config("test.missing_widget", {})
    assert unsupported.value.code == "validation_error"
    assert unsupported.value.fields is not None
    assert "kind" in unsupported.value.fields

    with pytest.raises(AppError) as unknown_key:
        validate_widget_config("count", {"group_by": "status", "bogus": 1})
    assert unknown_key.value.fields is not None
    assert "config.bogus" in unknown_key.value.fields


def test_widget_specs_are_immutable_and_default_config_is_frozen() -> None:
    for spec in WIDGET_SPECS.values():
        with pytest.raises(FrozenInstanceError):
            spec.label = "changed"  # type: ignore[misc]
        assert isinstance(spec.default_config, MappingProxyType)
        with pytest.raises(TypeError):
            cast(Any, spec.default_config)["group_by"] = "assignee"

    async def compute(ctx: Any) -> None:
        return None

    source: dict[str, object] = {"value": 3}
    spec = DashboardWidgetSpec(
        kind="test.frozen_config_widget",
        label="Frozen config",
        config_fields=("value",),
        default_config=source,
        validate=lambda raw: dict(raw or {}),
        compute=compute,
        default_title=lambda config: "Frozen config",
        render_csv=lambda widget: "",
    )
    source["value"] = 99
    assert spec.default_config["value"] == 3
    with pytest.raises(TypeError):
        cast(Any, spec.default_config)["value"] = 99


async def test_widget_data_rejects_unknown_kind() -> None:
    widget = DashboardWidget(kind="test.missing_widget", title="Missing", config={})
    with pytest.raises(AppError) as unsupported:
        await _widget_data(
            cast(Any, None),
            cast(Any, None),
            cast(Any, SimpleNamespace(workspace_id=1)),
            widget,
            cast(Any, None),
            DashboardFilters(),
        )
    assert unsupported.value.code == "validation_error"
    assert unsupported.value.fields is not None
    assert "kind" in unsupported.value.fields


def test_widget_registry_freeze_and_thaw_semantics() -> None:
    async def compute(ctx: Any) -> None:
        return None

    spec = DashboardWidgetSpec(
        kind="test.frozen_widget",
        label="Frozen",
        config_fields=(),
        default_config={},
        validate=lambda raw: dict(raw or {}),
        compute=compute,
        default_title=lambda config: "Frozen",
        render_csv=lambda widget: "",
    )
    with pytest.raises(RuntimeError, match="frozen"):
        register_widget_spec(spec)

    thaw_widget_registry()
    try:
        register_widget_spec(spec)
        assert WIDGET_SPECS["test.frozen_widget"] is spec
    finally:
        unregister_widget_spec(spec.kind)
        freeze_widget_registry()
    assert "test.frozen_widget" not in WIDGET_SPECS


def test_generated_dashboard_ui_metadata_is_fresh() -> None:
    committed = generate_ui_metadata.DASHBOARD_TARGET.read_text(encoding="utf-8")
    assert committed == generate_ui_metadata.render_dashboard_metadata()
