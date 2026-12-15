"""Password hashing (Argon2id) and the creation-time password policy."""

from __future__ import annotations

from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.errors import AppError

_hasher = PasswordHasher()

MIN_PASSWORD_LENGTH = 15
MAX_PASSWORD_LENGTH = 1024

# Embedded blocklist of common passwords (matched case-insensitively, exact
# whole-password match). Deliberately includes long variants so a >=15-char
# entry can still be rejected as too common.
COMMON_PASSWORDS: frozenset[str] = frozenset(
    {
        "password",
        "password1",
        "password12",
        "password123",
        "password1234",
        "password12345",
        "password123456",
        "password1234567",
        "password12345678",
        "123456",
        "1234567",
        "12345678",
        "123456789",
        "1234567890",
        "12341234",
        "qwerty",
        "qwerty123",
        "qwerty12345",
        "letmein",
        "letmein123",
        "admin",
        "admin123",
        "admin12345",
        "administrator",
        "changeme",
        "changeme123",
        "default",
        "dispatch",
        "dispatch123",
        "dispatch12345",
        "welcome",
        "welcome123",
        "welcome12345",
        "iloveyou",
        "monkey",
        "dragon",
        "football",
        "baseball",
        "superman",
        "trustno1",
        "sunshine1",
        "princess1",
        "master123",
        "shadow123",
        "ashley123",
        "michael1",
        "ninja123",
        "mustang1",
        "charlie1",
        "jordan123",
        "tigger123",
        "hello12345",
        "freedom123",
        "whatever123",
        "computer123",
        "correcthorsebatterystaple",
    }
)


def hash_password(password: str) -> str:
    """Hash *password* with Argon2id (never log or return the plaintext)."""
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Verification; any malformed stored hash is a mismatch.

    ``None`` (a single-sign-on-only account with no password) is a
    mismatch, never an error: password sign-in for such users fails
    closed through the same generic path as a wrong password.
    """
    if not password_hash:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError, InvalidHashError, ValueError:
        return False


@lru_cache(maxsize=1)
def dummy_password_hash() -> str:
    """A real Argon2id hash of a throwaway value, for timing-equalising
    verification when an account does not exist."""
    return hash_password("dispatch-dummy-password-for-timing")


def password_policy_reasons(
    password: str,
    *,
    username: str = "",
    email: str | None = None,
) -> list[str]:
    """All policy reasons *password* fails for the given identity (empty = ok)."""
    reasons: list[str] = []
    lowered = password.lower()
    if len(password) > MAX_PASSWORD_LENGTH:
        reasons.append(f"Password must be at most {MAX_PASSWORD_LENGTH} characters long.")
    if len(password) < MIN_PASSWORD_LENGTH:
        reasons.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if username and username.lower() in lowered:
        reasons.append("Password must not contain your username.")
    if email:
        local_part = email.split("@", 1)[0]
        if local_part and local_part.lower() in lowered:
            reasons.append("Password must not contain your email username.")
    if lowered in COMMON_PASSWORDS:
        reasons.append("Password is too common.")
    return reasons


def validate_password_policy(
    password: str,
    *,
    username: str = "",
    email: str | None = None,
) -> None:
    """Raise 422 password_policy with per-field reasons when policy fails."""
    reasons = password_policy_reasons(password, username=username, email=email)
    if reasons:
        raise AppError(
            "password_policy",
            "Password does not meet the policy requirements.",
            422,
            fields={"password": reasons},
        )
