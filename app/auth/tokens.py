"""API-token bearer authentication: generation, lookup, scope rules.

Plaintext tokens (``dsp_`` + urlsafe32) are shown once at creation; only
their SHA-256 hash is stored (see ``app.models.ApiToken``). Validation
lives here so both the CSRF middleware (which may waive CSRF only for a
token that actually validates) and ``get_current_user`` (which resolves
the caller and enforces scope/prefix rules) share one implementation.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.protocols import RequestLike
from app.models import ApiToken, User, utcnow

TOKEN_PREFIX = "dsp_"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Token-authenticated calls to these prefixes are always refused with
# ``scope_forbidden`` (enforced in the middleware and again in
# ``get_current_user``): instance administration, first-run setup, and
# token management itself.
_TOKEN_FORBIDDEN_PREFIXES = (
    "/api/v1/admin/",
    "/api/v1/setup/",
    "/api/v1/auth/tokens",
    "/api/v1/auth/mfa",
    "/api/v1/auth/sessions",
    "/api/v1/settings",
)
# Paths that are never CSRF-exempt, even for a validated token.
_TOKEN_CSRF_NEVER_EXEMPT_PATHS = frozenset(
    {
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
    }
)
_LAST_USED_THROTTLE = timedelta(minutes=1)


def generate_token() -> str:
    """A fresh plaintext token; callers show it once and store only its hash."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def bearer_plaintext(request: RequestLike) -> str | None:
    """The Bearer credential when the Authorization header carries one."""
    header = request.headers.get("authorization", "")
    scheme, _, credential = header.partition(" ")
    if scheme.lower() != "bearer" or not credential.strip():
        return None
    return credential.strip()


def is_token_forbidden_path(path: str) -> bool:
    """Whether token auth may never call *path* (admin/setup/token management)."""
    return path.startswith(_TOKEN_FORBIDDEN_PREFIXES)


def is_csrf_never_exempt_path(path: str) -> bool:
    """Login/logout and every setup path stay CSRF-bound under any header."""
    return path in _TOKEN_CSRF_NEVER_EXEMPT_PATHS or path.startswith("/api/v1/setup/")


def _is_live(row: ApiToken) -> bool:
    now = utcnow()
    if row.revoked_at is not None:
        return False
    return row.expires_at is None or row.expires_at > now


async def validate_token(db: AsyncSession, plaintext: str) -> ApiToken | None:
    """The token row when *plaintext* is a live token, else ``None`` (read-only)."""
    row = await db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(plaintext)))
    if row is None or not _is_live(row):
        return None
    return row


async def authenticate_token(db: AsyncSession, plaintext: str) -> tuple[ApiToken, User] | None:
    """Resolve a live token plus its user, throttling ``last_used_at`` writes.

    Returns ``None`` for unknown, revoked, or expired tokens and for tokens
    whose user no longer exists. Disabled users are returned so the caller
    can answer ``account_disabled`` distinctly (mirroring session auth).
    """
    row = await validate_token(db, plaintext)
    if row is None:
        return None
    user = await db.get(User, row.user_id)
    if user is None:
        return None
    if not user.is_disabled:
        now = utcnow()
        if row.last_used_at is None or now - row.last_used_at >= _LAST_USED_THROTTLE:
            row.last_used_at = now
            await db.commit()
    return row, user


def normalize_scopes(raw: object) -> list[str]:
    """Validate and normalise requested scopes; raises ``ValueError``.

    Accepted: ``None``/empty (defaults to ``["read"]``) or a list drawn
    from ``{"read", "write"}``. Duplicates collapse and the result is
    always in read-then-write order.
    """
    if raw is None:
        return ["read"]
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        raise ValueError("scopes must be a list of strings")
    unknown = [item for item in raw if item not in ("read", "write")]
    if unknown:
        raise ValueError(f"unknown scope(s): {', '.join(sorted(set(unknown)))}")
    if not raw:
        return ["read"]
    return [scope for scope in ("read", "write") if scope in raw]
