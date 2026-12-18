"""Double-submit CSRF tokens: HMAC-signed, bound to the login session.

The cookie (dispatch_csrf, not HttpOnly) holds the token; mutating requests
must echo it in the X-CSRF-Token header. The token is a random nonce plus an
HMAC over (binding, nonce) keyed by a per-process secret (single-replica
deployment), where the binding is the sha256 of the session cookie when one
is presented and the literal "anonymous" otherwise. A valid token
therefore cannot be transplanted across sessions, and a fresh token minted
on every csrf_invalid response lets the frontend retry exactly once.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from app.auth.net import cookie_secure_for
from app.auth.protocols import RequestLike, ResponseLike
from app.config import Settings

CSRF_COOKIE = "dispatch_csrf"
CSRF_HEADER = "X-CSRF-Token"
CSRF_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
_TOKEN_VERSION = "dispatch-csrf-v1"


def new_csrf_secret() -> bytes:
    return secrets.token_bytes(32)


def csrf_secret(request: RequestLike) -> bytes:
    """The per-process CSRF secret, created lazily for apps built by hand."""
    secret: bytes | None = getattr(request.app.state, "csrf_secret", None)
    if secret is None:
        secret = new_csrf_secret()
        request.app.state.csrf_secret = secret
    return secret


def session_binding(raw_session_token: str | None) -> str:
    if not raw_session_token:
        return "anonymous"
    digest = hashlib.sha256(raw_session_token.encode("utf-8")).hexdigest()
    return f"session:{digest}"


def request_binding(request: RequestLike) -> str:
    return session_binding(request.cookies.get("dispatch_session"))


def mint_csrf_token(secret: bytes, binding: str) -> str:
    nonce = secrets.token_urlsafe(16)
    mac = hmac.new(
        secret,
        f"{_TOKEN_VERSION}|{binding}|{nonce}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"{nonce}.{mac}"


def _expected_mac(secret: bytes, binding: str, nonce: str) -> str:
    return hmac.new(
        secret,
        f"{_TOKEN_VERSION}|{binding}|{nonce}".encode(),
        hashlib.sha256,
    ).hexdigest()


def validate_csrf_token(secret: bytes, binding: str, token: str | None) -> bool:
    if not token or "." not in token:
        return False
    nonce, _, mac = token.partition(".")
    if not nonce or not mac:
        return False
    return hmac.compare_digest(mac, _expected_mac(secret, binding, nonce))


def csrf_valid(request: RequestLike) -> bool:
    """Double-submit check: cookie and header must match and be HMAC-valid."""
    cookie_token = request.cookies.get(CSRF_COOKIE)
    header_token = request.headers.get(CSRF_HEADER)
    if not cookie_token or not header_token:
        return False
    if not hmac.compare_digest(cookie_token, header_token):
        return False
    return validate_csrf_token(csrf_secret(request), request_binding(request), cookie_token)


def fresh_csrf_token(request: RequestLike) -> str:
    return mint_csrf_token(csrf_secret(request), request_binding(request))


def fresh_csrf_token_for_session(request: RequestLike, raw_session_token: str) -> str:
    """Mint a token bound to a just-created session (login/bootstrap)."""
    return mint_csrf_token(csrf_secret(request), session_binding(raw_session_token))


def set_csrf_cookie(response: ResponseLike, request: RequestLike, token: str) -> None:
    settings: Settings = getattr(request.app.state, "settings", None) or Settings()
    response.set_cookie(
        CSRF_COOKIE,
        token,
        path="/",
        max_age=CSRF_MAX_AGE_SECONDS,
        httponly=False,
        secure=cookie_secure_for(request, settings),
        samesite="lax",
    )


def clear_csrf_cookie(response: ResponseLike, request: RequestLike) -> None:
    settings: Settings = getattr(request.app.state, "settings", None) or Settings()
    response.set_cookie(
        CSRF_COOKIE,
        "",
        path="/",
        max_age=0,
        httponly=False,
        secure=cookie_secure_for(request, settings),
        samesite="lax",
    )
