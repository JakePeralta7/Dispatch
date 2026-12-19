"""Anchor resolution shared by board statuses and task columns."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.ordering import initial_key, key_between
from app.services.anchors import (
    BOTH_ANCHORS_ONE_NONE,
    EQUAL_ANCHORS,
    REVERSED_ANCHORS,
    UNKNOWN_ANCHOR,
    AnchorError,
    find_anchor,
    position_key_between,
    require_ordered,
)


@dataclass
class Row:
    id: int
    position_key: str


def _rows() -> list[Row]:
    first = initial_key()
    second = key_between(first, None)
    third = key_between(second, None)
    return [Row(1, first), Row(2, second), Row(3, third)]


def _resolve(rows: list[Row], data: dict[str, object]) -> str:
    return position_key_between(
        rows,
        data,
        after_field="after_id",
        before_field="before_id",
        id_of=lambda row: row.id,
        key_of=lambda row: row.position_key,
    )


def test_between_two_anchors() -> None:
    rows = _rows()
    key = _resolve(rows, {"after_id": 1, "before_id": 3})
    assert rows[0].position_key < key < rows[2].position_key


def test_single_anchor_uses_its_adjacent_gap() -> None:
    rows = _rows()
    after = _resolve(rows, {"after_id": 1})
    before = _resolve(rows, {"before_id": 3})
    assert rows[0].position_key < after < rows[1].position_key
    assert rows[1].position_key < before < rows[2].position_key


def test_explicit_none_means_head_or_tail() -> None:
    rows = _rows()
    assert _resolve(rows, {"after_id": None}) < rows[0].position_key
    assert _resolve(rows, {"before_id": None}) > rows[-1].position_key


def test_empty_collection_head_and_tail_use_the_initial_key() -> None:
    assert _resolve([], {"after_id": None}) == initial_key()
    assert _resolve([], {"before_id": None}) == initial_key()


@pytest.mark.parametrize(
    "data", [{"after_id": 1, "before_id": None}, {"after_id": None, "before_id": 1}]
)
def test_both_anchors_with_one_none_is_ambiguous(data: dict[str, object]) -> None:
    with pytest.raises(AnchorError) as excinfo:
        _resolve(_rows(), data)
    assert excinfo.value.reason == BOTH_ANCHORS_ONE_NONE


def test_equal_anchors_are_ambiguous() -> None:
    with pytest.raises(AnchorError) as excinfo:
        _resolve(_rows(), {"after_id": 2, "before_id": 2})
    assert excinfo.value.reason == EQUAL_ANCHORS


@pytest.mark.parametrize("field", ["after_id", "before_id"])
def test_unknown_anchor_reports_its_field(field: str) -> None:
    with pytest.raises(AnchorError) as excinfo:
        _resolve(_rows(), {field: 999})
    assert excinfo.value.reason == UNKNOWN_ANCHOR
    assert excinfo.value.field == field


def test_reversed_anchors_are_rejected() -> None:
    with pytest.raises(AnchorError) as excinfo:
        _resolve(_rows(), {"after_id": 3, "before_id": 1})
    assert excinfo.value.reason == REVERSED_ANCHORS


def test_find_anchor_returns_index_and_row_or_none() -> None:
    rows = _rows()
    assert find_anchor(rows, 2, id_of=lambda row: row.id) == (1, rows[1])
    assert find_anchor(rows, 99, id_of=lambda row: row.id) is None


def test_require_ordered_accepts_ordered_and_absent_pairs() -> None:
    rows = _rows()
    require_ordered(rows[0], rows[2], key_of=lambda row: row.position_key)
    require_ordered(None, rows[0], key_of=lambda row: row.position_key)
    require_ordered(rows[0], None, key_of=lambda row: row.position_key)
    with pytest.raises(AnchorError):
        require_ordered(rows[2], rows[0], key_of=lambda row: row.position_key)
