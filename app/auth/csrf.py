"""Double-submit CSRF tokens: HMAC-signed, bound to the login session.

The cookie (dispatch_csrf, not HttpOnly) holds the token; mutating requests
must echo it in the X-CSRF-Token header. The token is ``nonce.expiry.mac``:
a random nonce, an expiry embedded inside the MAC, and an HMAC over
(binding, nonce, expiry) keyed by a per-process secret (single-replica
deployment), where the binding is the sha256 of the session cookie when one
is presented and the literal "anonymous" otherwise. A valid token therefore
cannot be transplanted across sessions or kept past its expiry, and a fresh
token minted on every csrf_invalid response lets the frontend retry exactly
once.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from app.auth.cookies import auth_cookie_args
from app.auth.protocols import RequestLike, ResponseLike

CSRF_COOKIE = "dispatch_csrf"
CSRF_HEADER = "X-CSRF-Token"
CSRF_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
_TOKEN_VERSION = "dispatch-csrf-v1"
_MAX_TOKEN_LEN = 256


def new_csrf_secret() -> bytes:
    return secrets.token_bytes(32)


def csrf_secret(request: RequestLike) -> bytes:
    """The per-process CSRF secret, created lazily for apps built by hand."""
    secret: bytes | None = getattr(request.app.state, "csrf_secret", None)
    if secret is None:
        secret = new_csrf_secret()
        request.app.state.csrf_secret = secret
    return secret


def constant_time_equals(left: str | None, right: str | None) -> bool:
    """Constant-time text equality that never raises on non-ASCII input."""
    if left is None or right is None:
        return False
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def session_binding(raw_session_token: str | None) -> str:
    if not raw_session_token:
        return "anonymous"
    digest = hashlib.sha256(raw_session_token.encode("utf-8")).hexdigest()
    return f"session:{digest}"


def request_binding(request: RequestLike) -> str:
    return session_binding(request.cookies.get("dispatch_session"))


def _expected_mac(secret: bytes, binding: str, nonce: str, expiry: int) -> str:
    material = f"{_TOKEN_VERSION}|{binding}|{nonce}|{expiry}".encode()
    return hmac.new(secret, material, hashlib.sha256).hexdigest()


def mint_csrf_token(
    secret: bytes,
    binding: str,
    *,
    max_age_seconds: int = CSRF_MAX_AGE_SECONDS,
    now: int | None = None,
) -> str:
    """Mint a signed token carrying its own expiry (epoch seconds)."""
    issued_at = int(time.time()) if now is None else now
    expiry = issued_at + max_age_seconds
    nonce = secrets.token_urlsafe(16)
    mac = _expected_mac(secret, binding, nonce, expiry)
    return f"{nonce}.{expiry}.{mac}"


def validate_csrf_token(
    secret: bytes,
    binding: str,
    token: str | None,
    *,
    now: int | None = None,
) -> bool:
    """Constant-time check of shape, embedded expiry and MAC for *binding*."""
    if not token or len(token) > _MAX_TOKEN_LEN or not token.isascii():
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    nonce, raw_expiry, mac = parts
    if not nonce or not mac:
        return False
    try:
        expiry = int(raw_expiry)
    except ValueError:
        return False
    current = int(time.time()) if now is None else now
    if expiry < current:
        return False
    return constant_time_equals(mac, _expected_mac(secret, binding, nonce, expiry))


def csrf_valid(request: RequestLike) -> bool:
    """Double-submit check: cookie and header must match and be HMAC-valid."""
    cookie_token = request.cookies.get(CSRF_COOKIE)
    header_token = request.headers.get(CSRF_HEADER)
    if not cookie_token or not header_token:
        return False
    if not constant_time_equals(cookie_token, header_token):
        return False
    return validate_csrf_token(csrf_secret(request), request_binding(request), cookie_token)


def fresh_csrf_token(request: RequestLike) -> str:
    return mint_csrf_token(csrf_secret(request), request_binding(request))


def fresh_csrf_token_for_session(request: RequestLike, raw_session_token: str) -> str:
    """Mint a token bound to a just-created session (login/bootstrap)."""
    return mint_csrf_token(csrf_secret(request), session_binding(raw_session_token))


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
