"""Status service: anchor/position-key resolution without a database.

These tests exercise the public `resolve_position_key` helper with in-memory
`TaskStatus` rows only: no session, no fixtures, no monkeypatching.
"""

from __future__ import annotations

import pytest

from app.errors import AppError
from app.models import TaskStatus
from app.ordering import initial_key, key_between
from app.services.statuses import resolve_position_key


def _status(status_id: int, position_key: str) -> TaskStatus:
    return TaskStatus(
        id=status_id,
        project_id=1,
        name=f"Status {status_id}",
        category="todo",
        position_key=position_key,
        is_default=False,
    )


def _collection() -> list[TaskStatus]:
    first = initial_key()
    second = key_between(first, None)
    third = key_between(second, None)
    return [_status(1, first), _status(2, second), _status(3, third)]


def test_after_only_anchor_sits_between_it_and_the_next() -> None:
    others = _collection()
    key = resolve_position_key(others, {"after_status_id": others[0].id})
    assert others[0].position_key < key < others[1].position_key


def test_after_last_anchor_appends() -> None:
    others = _collection()
    key = resolve_position_key(others, {"after_status_id": others[-1].id})
    assert key > others[-1].position_key


def test_before_only_anchor_sits_between_the_previous_and_it() -> None:
    others = _collection()
    key = resolve_position_key(others, {"before_status_id": others[2].id})
    assert others[1].position_key < key < others[2].position_key


def test_before_first_anchor_prepends() -> None:
    others = _collection()
    key = resolve_position_key(others, {"before_status_id": others[0].id})
    assert key < others[0].position_key


def test_head_and_tail_on_a_non_empty_collection() -> None:
    others = _collection()
    head = resolve_position_key(others, {"after_status_id": None})
    tail = resolve_position_key(others, {"before_status_id": None})
    assert head < others[0].position_key
    assert tail > others[-1].position_key


def test_ambiguous_anchors_map_to_invalid_position() -> None:
    # The generic ordering cases live in tests/test_anchors.py; this wrapper
    # test keeps the AppError translation for every ambiguous-anchor shape.
    others = _collection()
    for data in (
        {"after_status_id": others[0].id, "before_status_id": None},
        {"after_status_id": None, "before_status_id": others[0].id},
        {"after_status_id": others[1].id, "before_status_id": others[1].id},
    ):
        with pytest.raises(AppError) as excinfo:
            resolve_position_key(others, data)
        error = excinfo.value
        assert error.code == "invalid_position", data
        assert error.status == 422, data
        assert error.message == "Position is ambiguous.", data


@pytest.mark.parametrize("field", ["after_status_id", "before_status_id"])
def test_unknown_anchor_id(field: str) -> None:
    others = _collection()
    with pytest.raises(AppError) as excinfo:
        resolve_position_key(others, {field: 999})
    error = excinfo.value
    assert error.code == "invalid_position"
    assert error.status == 422
    assert error.message == "The anchor status does not exist in this project."


def test_reversed_anchors() -> None:
    others = _collection()
    with pytest.raises(AppError) as excinfo:
        resolve_position_key(
            others, {"after_status_id": others[2].id, "before_status_id": others[0].id}
        )
    error = excinfo.value
    assert error.code == "invalid_position"
    assert error.status == 422
    assert error.message == "The anchors are in the wrong order."
