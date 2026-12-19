"""Double-submit CSRF tokens: HMAC-signed, bound to the login session.

The cookie (dispatch_csrf, not HttpOnly) holds the token; mutating requests
must echo it in the X-CSRF-Token header. The token format, MAC and expiry
check come from the shared `quoin_auth.CsrfCodec`: `nonce.expiry.mac` over
length-prefixed fields, with the MAC verified before the inclusive expiry.
Dispatch keeps the host policy around it: the per-process secret (a
single-replica deployment), the cookie names, the 7-day TTL, the cookie
flags, and the binding -- sha256 of the raw session cookie when one is
presented, the literal "anonymous" otherwise. A valid token therefore
cannot be transplanted across sessions or kept past its expiry, and a fresh
token minted on every csrf_invalid response lets the frontend retry exactly
once.
"""

from __future__ import annotations

import secrets

from quoin_auth import CsrfCodec, session_binding
from quoin_auth import constant_time_equals as constant_time_equals

from app.auth.cookies import auth_cookie_args
from app.auth.protocols import RequestLike, ResponseLike

CSRF_COOKIE = "dispatch_csrf"
CSRF_HEADER = "X-CSRF-Token"
CSRF_MAX_AGE_SECONDS = 7 * 24 * 60 * 60


def new_csrf_secret() -> bytes:
    return secrets.token_bytes(32)


def csrf_secret(request: RequestLike) -> bytes:
    """The per-process CSRF secret, created lazily for apps built by hand."""
    secret: bytes | None = getattr(request.app.state, "csrf_secret", None)
    if secret is None:
        secret = new_csrf_secret()
        request.app.state.csrf_secret = secret
    return secret


def _codec(secret: bytes) -> CsrfCodec:
    """The shared codec for *secret*; version and length limit are its defaults."""
    return CsrfCodec(secret)


def request_binding(request: RequestLike) -> str:
    return session_binding(request.cookies.get("dispatch_session"))


def mint_csrf_token(
    secret: bytes,
    binding: str,
    *,
    max_age_seconds: int = CSRF_MAX_AGE_SECONDS,
    now: int | None = None,
) -> str:
    """Mint a signed token carrying its own expiry (epoch seconds)."""
    return _codec(secret).mint(binding, ttl_seconds=max_age_seconds, now=now)


def validate_csrf_token(
    secret: bytes,
    binding: str,
    token: str | None,
    *,
    now: int | None = None,
) -> bool:
    """Constant-time check of shape, MAC and embedded expiry for *binding*."""
    return _codec(secret).validate(binding, token, now=now)


def csrf_valid(request: RequestLike) -> bool:
    """Double-submit check: cookie and header must match and be HMAC-valid."""
    return _codec(csrf_secret(request)).valid_values(
        session_token=request.cookies.get("dispatch_session"),
        csrf_cookie=request.cookies.get(CSRF_COOKIE),
        csrf_header=request.headers.get(CSRF_HEADER),
    )


def fresh_csrf_token(request: RequestLike) -> str:
    return _codec(csrf_secret(request)).mint(
        request_binding(request), ttl_seconds=CSRF_MAX_AGE_SECONDS
    )


def fresh_csrf_token_for_session(request: RequestLike, raw_session_token: str) -> str:
    """Mint a token bound to a just-created session (login/bootstrap)."""
    return _codec(csrf_secret(request)).mint(
        session_binding(raw_session_token), ttl_seconds=CSRF_MAX_AGE_SECONDS
    )


def _csrf_cookie_args(request: RequestLike, *, max_age: int) -> dict[str, object]:
    return auth_cookie_args(request, max_age=max_age, httponly=False)


def set_csrf_cookie(response: ResponseLike, request: RequestLike, token: str) -> None:
    response.set_cookie(
        CSRF_COOKIE,
        token,
        **_csrf_cookie_args(request, max_age=CSRF_MAX_AGE_SECONDS),  # type: ignore[arg-type]
    )


def clear_csrf_cookie(response: ResponseLike, request: RequestLike) -> None:
    response.set_cookie(
        CSRF_COOKIE,
        "",
        **_csrf_cookie_args(request, max_age=0),  # type: ignore[arg-type]
    )
