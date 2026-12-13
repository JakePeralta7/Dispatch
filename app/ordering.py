"""Fractional-index ordering keys.

Keys sort with plain lexicographic comparison, so inserting between two
neighbours only rewrites one row. The well-known fractional-indexing scheme
(David Greenspan / rocicorp semantics) is implemented locally -- no
dependency -- with one adaptation for stable key length:

* the first :data:`KEY_WIDTH` characters are a fixed-width base-36 *integer
  part* centred on zero (appending/prepending just moves the integer), and
* anything after it is the classic *fraction* midpoint used when two keys
  share an integer part.

Repeated appends and prepends therefore grow a key by nothing at all, and
repeated insertion into the same gap grows it logarithmically (about one
character per five inserts), which is what :func:`needs_rebalance` watches.

The alphabet is uppercase ASCII letters and digits. That is deliberate: it
sorts identically under Postgres text ordering (digits before letters, A-Z in
order) regardless of the database's locale collation, so keys can be compared
and ordered by plain text.

Fractions are canonical: empty, or ending in a non-zero digit. ``key_between``
preserves that invariant, so generated keys stay valid inputs.
"""

from __future__ import annotations

from collections.abc import Sequence

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_BASE = len(ALPHABET)
_INDEX = {character: index for index, character in enumerate(ALPHABET)}
_ZERO = ALPHABET[0]

#: Width of the integer part; ~2.1e9 positions around zero.
KEY_WIDTH = 6
_INTEGER_SPAN = _BASE**KEY_WIDTH
_INTEGER_OFFSET = _INTEGER_SPAN // 2
_MIN_INTEGER = -_INTEGER_OFFSET
_MAX_INTEGER = _INTEGER_SPAN - _INTEGER_OFFSET - 1

#: A key longer than this is a rebalancing candidate (see `needs_rebalance`).
MAX_KEY_LENGTH = 64


def _to_base36(value: int) -> str:
    digits: list[str] = []
    while value:
        value, remainder = divmod(value, _BASE)
        digits.append(ALPHABET[remainder])
    return "".join(reversed(digits)) or _ZERO


def _encode_integer(value: int) -> str:
    if not _MIN_INTEGER <= value <= _MAX_INTEGER:
        raise ValueError(f"integer position {value} is outside the ordering range")
    return _to_base36(value + _INTEGER_OFFSET).rjust(KEY_WIDTH, _ZERO)


def _decode_integer(part: str) -> int:
    return int(part, _BASE) - _INTEGER_OFFSET


def _validate(key: str) -> None:
    if len(key) < KEY_WIDTH:
        raise ValueError(f"ordering key {key!r} is shorter than {KEY_WIDTH} characters")
    for character in key:
        if character not in _INDEX:
            raise ValueError(f"ordering key {key!r} contains {character!r}, outside the alphabet")
    fraction = key[KEY_WIDTH:]
    if fraction and fraction[-1] == _ZERO:
        raise ValueError(f"ordering key {key!r} has a fraction ending in the lowest digit")


def _midpoint(before: str, after: str | None) -> str:
    """A canonical fraction strictly between *before* (maybe empty) and *after*."""
    if after is not None:
        common = 0
        while common < len(before) and common < len(after) and before[common] == after[common]:
            common += 1
        if common:
            return after[:common] + _midpoint(before[common:], after[common:])

    digit_before = _INDEX[before[0]] if before else 0
    digit_after = _INDEX[after[0]] if after else _BASE

    if digit_after - digit_before > 1:
        return ALPHABET[(digit_before + digit_after) // 2]
    if digit_after == digit_before:
        # Only with an empty *before* and an *after* starting at the lowest
        # digit: keep that digit and find something smaller after it.
        assert after is not None
        return _ZERO + _midpoint("", after[1:])
    # Consecutive leading digits.
    if after is not None and len(after) > 1:
        return after[:1]
    return ALPHABET[digit_before] + _midpoint(before[1:], None)


def initial_key() -> str:
    """The first key for an empty list (the middle of the integer range)."""
    return _encode_integer(0)


def key_between(before: str | None, after: str | None) -> str:
    """Return a key that sorts strictly between *before* and *after*.

    ``None`` means "no neighbour": ``key_between(None, None)`` is the initial
    key, ``key_between(None, k)`` inserts at the head and ``key_between(k,
    None)`` appends at the tail.
    """
    if before is not None:
        _validate(before)
    if after is not None:
        _validate(after)
    if before is not None and after is not None and before >= after:
        raise ValueError(f"before key {before!r} must sort before after key {after!r}")

    if before is None and after is None:
        return initial_key()
    if before is None:
        assert after is not None
        integer = _decode_integer(after[:KEY_WIDTH])
        if integer > _MIN_INTEGER:
            return _encode_integer(integer - 1)
        fraction = after[KEY_WIDTH:]
        if not fraction:
            raise ValueError("cannot insert before the smallest possible key")
        return _encode_integer(integer) + _midpoint("", fraction)
    if after is None:
        integer = _decode_integer(before[:KEY_WIDTH])
        if integer < _MAX_INTEGER:
            return _encode_integer(integer + 1)
        return _encode_integer(integer) + _midpoint(before[KEY_WIDTH:], None)

    before_integer = _decode_integer(before[:KEY_WIDTH])
    after_integer = _decode_integer(after[:KEY_WIDTH])
    if before_integer == after_integer:
        return _encode_integer(before_integer) + _midpoint(before[KEY_WIDTH:], after[KEY_WIDTH:])
    if after_integer - before_integer > 1:
        return _encode_integer((before_integer + after_integer) // 2)
    # Adjacent integer parts: any key in the lower integer part is below
    # *after*, so extend the lower fraction upward.
    return _encode_integer(before_integer) + _midpoint(before[KEY_WIDTH:], None)


def needs_rebalance(keys: Sequence[str], *, max_length: int = MAX_KEY_LENGTH) -> bool:
    """Whether any key in *keys* has grown past *max_length*.

    Repeated insertion into the same gap lengthens the fraction by roughly one
    digit per five inserts; when a key crosses the threshold the owning service
    should rewrite the column's keys with evenly spaced fresh ones.
    """
    return any(len(key) > max_length for key in keys)
