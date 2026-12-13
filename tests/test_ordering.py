from __future__ import annotations

import random

import pytest

from app.ordering import (
    ALPHABET,
    KEY_WIDTH,
    MAX_KEY_LENGTH,
    initial_key,
    key_between,
    needs_rebalance,
)


def test_initial_key_is_central_and_valid() -> None:
    key = initial_key()
    assert len(key) == KEY_WIDTH
    assert set(key) <= set(ALPHABET)
    assert key == key_between(None, None)


def test_head_and_tail_inserts() -> None:
    first = initial_key()
    head = key_between(None, first)
    tail = key_between(first, None)
    assert head < first < tail
    # A second head/tail insert stays on the correct side of the first one.
    assert key_between(None, head) < head
    assert key_between(tail, None) > tail


def test_random_insertions_stay_ordered_unique_and_between() -> None:
    rng = random.Random(1234)
    keys = [initial_key()]
    for _ in range(300):
        index = rng.randrange(len(keys) + 1)
        before = keys[index - 1] if index > 0 else None
        after = keys[index] if index < len(keys) else None
        key = key_between(before, after)
        if before is not None:
            assert before < key
        if after is not None:
            assert key < after
        keys.insert(index, key)
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)


def test_repeated_append_keeps_keys_short() -> None:
    key = initial_key()
    for _ in range(5000):
        key = key_between(key, None)
    assert len(key) <= MAX_KEY_LENGTH


def test_repeated_prepend_keeps_keys_short() -> None:
    key = initial_key()
    for _ in range(5000):
        key = key_between(None, key)
    assert len(key) <= MAX_KEY_LENGTH


def test_same_gap_insertions_grow_logarithmically_then_rebalance() -> None:
    lower = initial_key()
    upper = key_between(lower, None)
    key = lower
    keys: list[str] = []
    for _ in range(200):
        key = key_between(key, upper)
        keys.append(key)
    assert not needs_rebalance(keys)
    assert len(key) < MAX_KEY_LENGTH
    for _ in range(300):
        key = key_between(key, upper)
        keys.append(key)
    assert needs_rebalance(keys)


def test_needs_rebalance_threshold() -> None:
    assert needs_rebalance([]) is False
    assert needs_rebalance(["I00000", "I0000I"]) is False
    assert needs_rebalance(["I" * (MAX_KEY_LENGTH + 1)]) is True
    assert needs_rebalance(["I" * 5], max_length=4) is True


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("I00001", "I00000"),
        ("I00000", "I00000"),
    ],
)
def test_reversed_or_equal_neighbours_rejected(before: str, after: str) -> None:
    with pytest.raises(ValueError, match="must sort before"):
        key_between(before, after)


@pytest.mark.parametrize("key", ["!", "00000!"])
def test_invalid_keys_rejected(key: str) -> None:
    with pytest.raises(ValueError):
        key_between(key, None)


def test_integer_part_may_end_in_lowest_digit() -> None:
    key = "000000"  # only a non-empty *fraction* may not end in 0
    assert key_between(key, None) > key


def test_fraction_ending_in_lowest_digit_rejected() -> None:
    with pytest.raises(ValueError, match="lowest digit"):
        key_between("I00000A0", None)
