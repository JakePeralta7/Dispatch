"""Share-link token, unlock-token and throttle units (no database)."""

from __future__ import annotations

from datetime import timedelta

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


def test_throttle_window_expiry_and_bounded_keys() -> None:
    clock = [0.0]
    throttle = ShareAccessThrottle(now=lambda: clock[0], limit=2, window_seconds=10.0, max_keys=2)
    assert throttle.allow("a")
    assert throttle.allow("a")
    assert not throttle.allow("a")
    clock[0] = 10.0
    assert throttle.allow("a")
    # Bounded: a third distinct key evicts instead of growing without limit.
    assert throttle.allow("b")
    assert throttle.allow("c")
    assert throttle.tracked_count() <= 2
    throttle.reset()
    assert throttle.tracked_count() == 0
