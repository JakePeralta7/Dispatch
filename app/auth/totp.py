"""Dependency-free RFC 6238 TOTP (SHA-1, 6 digits, 30-second steps).

The same algorithm every authenticator app implements: a base32 secret,
HMAC-SHA1 over the big-endian time step, dynamic truncation, modulo
``10**digits``. Verification is constant-time per candidate and accepts a
one-step window in each direction for clock skew; the caller passes the
highest already-accepted step so a code cannot be replayed (``last_used_step``
in ``user_mfa``).

No secret ever appears in an exception or log line; helpers return plain
strings and the caller owns storage/encryption.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

SECRET_BYTES = 20
DIGITS = 6
PERIOD_SECONDS = 30
WINDOW_STEPS = 1
_BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def generate_secret(num_bytes: int = SECRET_BYTES) -> str:
    """A fresh base32 (no padding) TOTP secret."""
    raw = secrets.token_bytes(num_bytes)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def normalize_secret(secret: str) -> str:
    """Canonical uppercase base32: strip spaces/hyphens and padding."""
    return "".join(secret.split()).replace("-", "").rstrip("=").upper()


def decode_secret(secret: str) -> bytes:
    """Decode a base32 secret; raises ``ValueError`` on malformed input."""
    normalized = normalize_secret(secret)
    if not normalized:
        raise ValueError("empty TOTP secret")
    if any(char not in _BASE32_ALPHABET for char in normalized):
        raise ValueError("TOTP secret is not base32")
    padded = normalized + "=" * (-len(normalized) % 8)
    return base64.b32decode(padded, casefold=True)


def time_step(at: datetime | float, *, period: int = PERIOD_SECONDS) -> int:
    """The integer time step containing *at* (epoch seconds // period)."""
    seconds = at.timestamp() if isinstance(at, datetime) else float(at)
    return int(seconds // period)


def hotp(secret: str, counter: int, *, digits: int = DIGITS) -> str:
    """RFC 4226 HOTP for *counter* as a zero-padded string."""
    key = decode_secret(secret)
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(binary % (10**digits)).zfill(digits)


def totp(
    secret: str,
    at: datetime | float,
    *,
    period: int = PERIOD_SECONDS,
    digits: int = DIGITS,
    offset_steps: int = 0,
) -> str:
    """The TOTP code for *at*, optionally shifted by whole steps (tests)."""
    return hotp(secret, time_step(at, period=period) + offset_steps, digits=digits)


def normalize_code(code: str) -> str:
    """Accept ``123 456`` / ``123-456`` as ``123456``."""
    return "".join(code.split()).replace("-", "")


def verify(
    secret: str,
    code: str,
    at: datetime | float,
    *,
    window: int = WINDOW_STEPS,
    last_used_step: int | None = None,
    period: int = PERIOD_SECONDS,
    digits: int = DIGITS,
) -> int | None:
    """The matching time step, or None.

    A match is rejected when it is not strictly newer than
    *last_used_step*: that is the replay guard for a code accepted once.
    """
    candidate = normalize_code(code)
    if len(candidate) != digits or not candidate.isdigit():
        return None
    current = time_step(at, period=period)
    matched: int | None = None
    for step in range(current - window, current + window + 1):
        expected = hotp(secret, step, digits=digits)
        if hmac.compare_digest(expected, candidate):
            matched = step
    if matched is None:
        return None
    if last_used_step is not None and matched <= last_used_step:
        return None
    return matched


def provisioning_uri(secret: str, *, account_name: str, issuer: str) -> str:
    """``otpauth://`` URI an authenticator app can scan or parse."""
    label = f"{issuer}:{account_name}"
    query = urlencode(
        {
            "secret": normalize_secret(secret),
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": PERIOD_SECONDS,
        }
    )
    return f"otpauth://totp/{quote(label, safe=':')}?{query}"


def current_code(secret: str, *, at: datetime | None = None) -> str:
    """Convenience for CLI/tests: the code for now (never logged by the app)."""
    return totp(secret, at if at is not None else datetime.now(UTC))
