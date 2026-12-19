"""Shared after/before anchor resolution for fractional ordered rows.

Boards (statuses) and columns (tasks) are both ordered by ``position_key``
and reordered by naming the row that should precede or follow the moved
one. This module owns what every caller repeats: distinguishing an omitted
anchor from an explicit ``None`` (head/tail), finding the anchor in the
ordered collection, rejecting ambiguous or reversed pairs, and turning the
resolved pair into the next key. Callers translate :class:`AnchorError`
reasons into their own API errors, keeping their existing messages.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from app.ordering import key_between

#: Anchor request failure reasons, mapped to caller-specific API errors.
BOTH_ANCHORS_ONE_NONE = "both_anchors_one_none"
EQUAL_ANCHORS = "equal_anchors"
UNKNOWN_ANCHOR = "unknown_anchor"
REVERSED_ANCHORS = "reversed_anchors"


class AnchorError(ValueError):
    """A malformed anchor request; ``reason`` is one of the constants above."""

    def __init__(self, reason: str, field: str) -> None:
        self.reason = reason
        self.field = field
        super().__init__(f"{field}: {reason}")


def find_anchor[T](
    rows: Sequence[T], anchor_id: object, *, id_of: Callable[[T], object]
) -> tuple[int, T] | None:
    """The (index, row) of *anchor_id* in *rows*, or None when it is absent."""
    for index, row in enumerate(rows):
        if id_of(row) == anchor_id:
            return index, row
    return None


def require_ordered[T](after: T | None, before: T | None, *, key_of: Callable[[T], str]) -> None:
    """Reject a pair whose keys are equal or reversed (after must sort first)."""
    if after is not None and before is not None and not key_of(after) < key_of(before):
        raise AnchorError(REVERSED_ANCHORS, "position")


def position_key_between[T](
    rows: Sequence[T],
    data: Mapping[str, object],
    *,
    after_field: str,
    before_field: str,
    id_of: Callable[[T], object],
    key_of: Callable[[T], str],
) -> str:
    """The key for a PATCH-style after/before request against ordered *rows*.

    Key presence matters: an explicit ``None`` means head/tail. Supplying
    both fields with one ``None`` value, or equal anchor ids, is ambiguous;
    two anchors must already be in after-then-before order.
    """
    has_after = after_field in data
    has_before = before_field in data
    if has_after and has_before:
        after_id = data[after_field]
        before_id = data[before_field]
        if after_id is None or before_id is None:
            raise AnchorError(BOTH_ANCHORS_ONE_NONE, "position")
        if after_id == before_id:
            raise AnchorError(EQUAL_ANCHORS, "position")
        _, after = _known(rows, after_id, after_field, id_of)
        _, before = _known(rows, before_id, before_field, id_of)
        # Key order is the invariant key_between needs; row index order is
        # not required of callers and would reject valid unsorted input.
        require_ordered(after, before, key_of=key_of)
        return key_between(key_of(after), key_of(before))

    if has_after:
        anchor_id = data[after_field]
        if anchor_id is None:
            return key_between(None, key_of(rows[0]) if rows else None)
        index, anchor = _known(rows, anchor_id, after_field, id_of)
        following = key_of(rows[index + 1]) if index + 1 < len(rows) else None
        return key_between(key_of(anchor), following)

    anchor_id = data[before_field]
    if anchor_id is None:
        return key_between(key_of(rows[-1]) if rows else None, None)
    index, anchor = _known(rows, anchor_id, before_field, id_of)
    previous = key_of(rows[index - 1]) if index > 0 else None
    return key_between(previous, key_of(anchor))


def _known[T](
    rows: Sequence[T],
    anchor_id: object,
    field: str,
    id_of: Callable[[T], object],
) -> tuple[int, T]:
    found = find_anchor(rows, anchor_id, id_of=id_of)
    if found is None:
        raise AnchorError(UNKNOWN_ANCHOR, field)
    return found
