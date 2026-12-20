"""Pure custom-field value validation: no database, just the definition rules."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.errors import AppError
from app.models import CustomField
from app.services.custom_fields import parse_value, render_legacy


def _field(field_type: str, options: list[dict] | None = None) -> CustomField:
    return CustomField(
        id=1,
        workspace_id=1,
        name="Field",
        field_type=field_type,
        options=options or [],
    )


def _rejected(field: CustomField, raw: object) -> str:
    with pytest.raises(AppError) as caught:
        parse_value(field, raw, "value")
    return caught.value.code


def test_empty_values_clear() -> None:
    for field_type in ("text", "number", "date", "single_select", "multi_select", "checkbox"):
        field = _field(field_type, [{"id": "a", "label": "A"}])
        assert parse_value(field, None, "value") is None
        assert parse_value(field, "", "value") is None
        if field_type != "checkbox":
            assert parse_value(field, [], "value") is None


def test_text_values_are_trimmed_and_bounded() -> None:
    field = _field("text")
    parsed = parse_value(field, "  hello  ", "value")
    assert parsed is not None and parsed.value_json == "hello" and parsed.text == "hello"
    assert _rejected(field, "x" * 2001) == "invalid_custom_field_value"
    assert _rejected(field, 3) == "invalid_custom_field_value"


def test_number_values_are_finite_and_bounded() -> None:
    field = _field("number")
    parsed = parse_value(field, 12.5, "value")
    assert parsed is not None and parsed.number == Decimal("12.5")
    assert _rejected(field, True) == "invalid_custom_field_value"
    assert _rejected(field, "12") == "invalid_custom_field_value"
    assert _rejected(field, float("nan")) == "invalid_custom_field_value"
    assert _rejected(field, 10**16) == "invalid_custom_field_value"


def test_date_values_are_iso_dates() -> None:
    field = _field("date")
    parsed = parse_value(field, "2026-12-20", "value")
    assert parsed is not None and parsed.value_json == "2026-12-20"
    assert str(parsed.value_date) == "2026-12-20"
    assert _rejected(field, "2026-13-01") == "invalid_custom_field_value"
    assert _rejected(field, "20/12/2026") == "invalid_custom_field_value"


def test_select_values_resolve_ids_and_labels() -> None:
    field = _field(
        "single_select",
        [{"id": "todo", "label": "To do"}, {"id": "done", "label": "Done"}],
    )
    for raw in ("todo", "To do", "done", "DONE"):
        assert parse_value(field, raw, "value") is not None
    assert _rejected(field, "nope") == "invalid_custom_field_option"

    multi = _field(
        "multi_select",
        [{"id": "red", "label": "Red"}, {"id": "blue", "label": "Blue"}],
    )
    parsed = parse_value(multi, ["Red", "red", "blue"], "value")
    assert parsed is not None and parsed.option_ids == ["red", "blue"]
    assert parse_value(multi, [], "value") is None
    assert _rejected(multi, "red") == "invalid_custom_field_value"


def test_checkbox_is_strict_boolean() -> None:
    field = _field("checkbox")
    parsed = parse_value(field, False, "value")
    assert parsed is not None and parsed.value_json is False and parsed.boolean is False
    assert _rejected(field, "false") == "invalid_custom_field_value"


def test_render_legacy_uses_labels_for_selects() -> None:
    single = _field("single_select", [{"id": "todo", "label": "To do"}])
    assert render_legacy(single, "todo") == "To do"
    multi = _field("multi_select", [{"id": "red", "label": "Red"}, {"id": "blue", "label": "Blue"}])
    assert render_legacy(multi, ["red", "blue"]) == ["Red", "Blue"]
    text = _field("text")
    assert render_legacy(text, "hello") == "hello"
