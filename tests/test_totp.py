"""RFC 4226/6238 TOTP vectors, windowing, replay protection and URI shape."""

from __future__ import annotations

import base64
from datetime import UTC, datetime

import pytest

from app.auth import totp

# RFC test seed: the ASCII string "12345678901234567890".
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode("ascii").rstrip("=")


def _at(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


# RFC 4226 Appendix D (HMAC-SHA1, 6 digits).
HOTP_VECTORS = [
    (0, "755224"),
    (1, "287082"),
    (2, "359152"),
    (3, "969429"),
    (4, "338314"),
    (5, "254676"),
    (6, "287922"),
    (7, "162583"),
    (8, "399871"),
    (9, "520489"),
]


# RFC 6238 Appendix B (8-digit codes; our default is 6).
TOTP_VECTORS = [
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]


@pytest.mark.parametrize(("counter", "expected"), HOTP_VECTORS)
def test_hotp_rfc4226_vectors(counter: int, expected: str) -> None:
    assert totp.hotp(RFC_SECRET, counter) == expected


@pytest.mark.parametrize(("seconds", "expected"), TOTP_VECTORS)
def test_totp_rfc6238_vectors(seconds: int, expected: str) -> None:
    assert totp.totp(RFC_SECRET, _at(seconds), digits=8) == expected


def test_verify_accepts_one_step_window_and_rejects_two() -> None:
    now = _at(1_111_111_111)
    previous = totp.totp(RFC_SECRET, now, offset_steps=-1)
    next_code = totp.totp(RFC_SECRET, now, offset_steps=1)
    too_old = totp.totp(RFC_SECRET, now, offset_steps=-2)
    assert totp.verify(RFC_SECRET, previous, now) is not None
    assert totp.verify(RFC_SECRET, next_code, now) is not None
    assert totp.verify(RFC_SECRET, too_old, now) is None


def test_verify_rejects_a_replayed_step() -> None:
    now = _at(1_111_111_111)
    code = totp.totp(RFC_SECRET, now)
    step = totp.verify(RFC_SECRET, code, now, last_used_step=None)
    assert step is not None
    assert totp.verify(RFC_SECRET, code, now, last_used_step=step) is None
    # The next code is still newer than the accepted step.
    later = totp.totp(RFC_SECRET, now, offset_steps=1)
    assert totp.verify(RFC_SECRET, later, now, last_used_step=step) is not None


def test_verify_normalizes_spaces_and_hyphens() -> None:
    now = _at(1_111_111_111)
    raw = totp.totp(RFC_SECRET, now)
    spaced = f"{raw[:3]} {raw[3:]}"
    assert totp.verify(RFC_SECRET, spaced, now) is not None


def test_verify_rejects_non_code_input() -> None:
    now = _at(1_111_111_111)
    assert totp.verify(RFC_SECRET, "", now) is None
    assert totp.verify(RFC_SECRET, "12345", now) is None
    assert totp.verify(RFC_SECRET, "abcdef", now) is None


def test_generated_secret_is_base32_and_unique() -> None:
    first = totp.generate_secret()
    second = totp.generate_secret()
    assert first != second
    assert len(first) == 32
    assert all(char in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567" for char in first)


def test_malformed_secret_raises_value_error() -> None:
    with pytest.raises(ValueError):
        totp.hotp("not-base32-!", 0)


def test_provisioning_uri_carries_issuer_and_secret() -> None:
    uri = totp.provisioning_uri("JBSWY3DPEHPK3PXP", account_name="alice", issuer="Dispatch")
    assert uri.startswith("otpauth://totp/")
    assert "issuer=Dispatch" in uri
    assert "secret=JBSWY3DPEHPK3PXP" in uri
    assert "digits=6" in uri
    assert "period=30" in uri
