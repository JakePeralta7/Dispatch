"""Pure board lifecycle invariants: no database, no HTTP, no app.main.

The board half of OOP-12: the default/last/in-use decisions are ordinary
functions over in-memory `Board` rows, and the router is only allowed to
translate HTTP. The scans at the bottom are the ratchet that keeps SQL,
commits and invariant errors from creeping back into `app/api/boards.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.errors import AppError
from app.models import Board
from app.services.boards import (
    check_unset_default,
    ensure_deletable,
    next_is_default,
    survivor_after_delete,
)

APP_ROOT = Path(__file__).resolve().parents[1] / "app"
BOARDS_ROUTER = APP_ROOT / "api" / "boards.py"
BOARDS_SERVICE = APP_ROOT / "services" / "boards.py"

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def _board(id: int, created_at: datetime, *, is_default: bool = False) -> Board:
    return Board(
        id=id, project_id=1, name=f"Board {id}", is_default=is_default, created_at=created_at
    )


# --- create: the first board is default, later ones only on request ----------


def test_first_board_becomes_default_even_when_not_requested() -> None:
    assert next_is_default([], requested=False) is True


def test_later_boards_are_default_only_when_requested() -> None:
    boards = [_board(1, BASE, is_default=True)]
    assert next_is_default(boards, requested=False) is False
    assert next_is_default(boards, requested=True) is True


# --- patch: never leave the project without a default ------------------------


def test_unset_default_is_refused_on_the_current_default() -> None:
    with pytest.raises(AppError) as raised:
        check_unset_default(_board(1, BASE, is_default=True), False)
    error = raised.value
    assert error.code == "default_required"
    assert error.status == 422
    assert error.fields == {"is_default": ["Make another board the default instead."]}


@pytest.mark.parametrize("requested", [None, False])
def test_unset_default_allows_noop_and_non_defaults(requested: bool | None) -> None:
    check_unset_default(_board(1, BASE, is_default=True), None)
    check_unset_default(_board(1, BASE, is_default=False), requested)


def test_unset_default_allows_promoting_any_board() -> None:
    check_unset_default(_board(1, BASE, is_default=True), True)
    check_unset_default(_board(1, BASE, is_default=False), True)


# --- delete: keep the last board, promote the earliest survivor --------------


def test_last_board_cannot_be_deleted() -> None:
    with pytest.raises(AppError) as raised:
        ensure_deletable([_board(1, BASE, is_default=True)])
    assert raised.value.code == "last_board"
    assert raised.value.status == 409


def test_any_two_boards_are_deletable() -> None:
    ensure_deletable([_board(1, BASE), _board(2, BASE + timedelta(days=1))])


def test_deleting_the_default_promotes_the_earliest_survivor() -> None:
    earliest = _board(2, BASE)
    latest = _board(3, BASE + timedelta(days=2))
    default = _board(1, BASE + timedelta(days=1), is_default=True)
    assert survivor_after_delete([default, earliest, latest], default) is earliest


def test_promotion_breaks_created_at_ties_by_id() -> None:
    lower_id = _board(4, BASE)
    higher_id = _board(9, BASE)
    default = _board(1, BASE + timedelta(days=1), is_default=True)
    assert survivor_after_delete([default, higher_id, lower_id], default) is lower_id


def test_deleting_a_non_default_promotes_nobody() -> None:
    default = _board(1, BASE, is_default=True)
    other = _board(2, BASE + timedelta(days=1))
    assert survivor_after_delete([default, other], other) is None


# --- ratchet: the router stays parse -> service -> serialize ------------------

_FORBIDDEN_IN_ROUTER = (
    "select(",
    "update(",
    "db.execute",
    "db.commit",
    "db.delete",
    "db.scalar",
    "with_for_update",
    "Board(",
    "board_read(",
    "conflict(",
    "validation_error(",
    "not_found(",
)


def test_boards_router_holds_no_lifecycle_implementation() -> None:
    source = BOARDS_ROUTER.read_text(encoding="utf-8")
    for needle in _FORBIDDEN_IN_ROUTER:
        assert needle not in source, f"{needle!r} is still implemented in the boards router"
    assert "_project_boards" not in source


# --- ratchet: each invariant code has exactly one owner -----------------------

# The status half of the same lifecycle is deliberately deferred: the
# unmerged status-service branch owns app/api/statuses.py, so the shared
# "default_required" code still appears there until that slice lands.
_ALLOWED_CODE_OWNERS = {
    "last_board": {BOARDS_SERVICE},
    "board_in_use": {BOARDS_SERVICE},
    "default_required": {BOARDS_SERVICE, APP_ROOT / "api" / "statuses.py"},
}


def test_board_invariant_codes_have_one_owner() -> None:
    sources = {path: path.read_text(encoding="utf-8") for path in APP_ROOT.rglob("*.py")}
    for code, allowed in _ALLOWED_CODE_OWNERS.items():
        owners = {path for path, text in sources.items() if f'"{code}"' in text}
        assert owners == allowed, f"{code} is constructed in {sorted(map(str, owners))}"
