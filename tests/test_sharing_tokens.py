"""Share-link token, unlock-token and throttle units (no database)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.schemas.sharing import ShareLinkCreate
from app.services.sharing import (
    ShareAccessThrottle,
    hash_share_token,
    issue_unlock_token,
    new_share_token,
    verify_unlock_token,
)

SECRET = "unit-test-secret-material-32-bytes"


def test_tokens_are_hashed_prefixed_and_never_equal_plaintext() -> None:
    token, digest, prefix = new_share_token()
    assert token != digest
    assert len(digest) == 64 and all(char in "0123456789abcdef" for char in digest)
    assert prefix == token[:12] and token.startswith(prefix)
    assert hash_share_token(token) == digest
    # A different token never collides with the stored digest.
    other, other_digest, _ = new_share_token()
    assert other != token and other_digest != digest


def test_unlock_token_roundtrip_rejects_tamper_wrong_link_wrong_secret_and_expiry() -> None:
    token, expires_at = issue_unlock_token(SECRET, share_id=7)
    assert verify_unlock_token(SECRET, 7, token)
    assert not verify_unlock_token(SECRET, 8, token)
    assert not verify_unlock_token("another-secret-material-32-bytes!!", 7, token)
    assert not verify_unlock_token(SECRET, 7, token[:-1] + ("0" if token[-1] != "0" else "1"))
    assert not verify_unlock_token(SECRET, 7, "not-a-token")
    assert not verify_unlock_token(SECRET, 7, None)
    assert not verify_unlock_token(SECRET, 7, token, now=expires_at + timedelta(seconds=1))


def test_unlock_token_is_bound_to_the_link_secret_material() -> None:
    token, _expires = issue_unlock_token(SECRET, 7, "binding-a")
    assert verify_unlock_token(SECRET, 7, token, binding="binding-a")
    # A rotated password/token digest invalidates the outstanding proof.
    assert not verify_unlock_token(SECRET, 7, token, binding="binding-b")


def test_non_ascii_unlock_signature_is_a_clean_false() -> None:
    token, _expires = issue_unlock_token(SECRET, 7)
    tampered = token[:-1] + "\u00e9"
    assert verify_unlock_token(SECRET, 7, tampered) is False


def test_throttle_never_evicts_a_live_window() -> None:
    clock = [0.0]
    throttle = ShareAccessThrottle(now=lambda: clock[0], limit=1, window_seconds=10.0, max_keys=2)
    assert throttle.allow("password")
    assert not throttle.allow("password")
    assert throttle.allow("flood-1")
    # The key map is full of live windows: a new key gets no budget, and the
    # exhausted password window is still exhausted.
    assert not throttle.allow("flood-2")
    assert not throttle.allow("password")
    clock[0] = 11.0
    assert throttle.allow("flood-2")


def test_naive_expires_at_is_normalized_to_utc() -> None:
    payload = ShareLinkCreate(scope="project", expires_at=datetime(2026, 1, 2, 3, 4, 5))
    assert payload.expires_at is not None
    assert payload.expires_at.tzinfo == UTC
    aware = ShareLinkCreate(scope="project", expires_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    assert aware.expires_at == payload.expires_at


def test_throttle_window_expiry_and_bounded_keys() -> None:
    clock = [0.0]
    throttle = ShareAccessThrottle(now=lambda: clock[0], limit=2, window_seconds=10.0, max_keys=2)
    assert throttle.allow("a")
    assert throttle.allow("a")
    assert not throttle.allow("a")
    clock[0] = 10.0
    assert throttle.allow("a")
    # Bounded: at capacity a new key is refused, never at the cost of a live one.
    assert throttle.allow("b")
    assert not throttle.allow("c")
    assert throttle.tracked_count() <= 2
    clock[0] = 21.0
    assert throttle.allow("c")
    throttle.reset()
    assert throttle.tracked_count() == 0
