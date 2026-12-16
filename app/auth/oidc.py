"""OpenID Connect authorization-code client for human single sign-on.

Pattern source: the Gateway human OIDC flow (discovery with issuer
validation, PKCE S256, state/nonce cookie, JWKS id_token validation,
find-or-create by immutable subject). This module is Dispatch's own
implementation behind the repo layering: it imports no HTTP framework
types (the API layer owns routes/cookies), and every network call goes
through the client factory, the seam tests use to plug in a fake
issuer transport.

Security posture, phase 1:

- Discovery is fetched from the configured issuer and its issuer
  must match the configuration before any endpoint is trusted.
- PKCE is always S256; a state cookie binds the callback to the
  browser that started the flow (HMAC-signed, 5-minute expiry).
- id_tokens are verified against the issuer JWKS with an RS256-family
  algorithm allowlist, then iss/aud/exp/nbf/iat/sub/nonce are checked.
- Provisioning is by sub only: no email auto-linking, the new user
  is a plain account (never instance admin), and role/group claims are
  ignored entirely (memberships stay database-managed).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from joserfc import jwt as jose_jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User

if TYPE_CHECKING:
    import httpx

OIDC_STATE_COOKIE = "dispatch_oidc_state"
STATE_MAX_AGE_SECONDS = 300
SCOPES = "openid profile email"
ALLOWED_ID_TOKEN_ALGS = frozenset({"RS256", "RS384", "RS512"})
_CLAIM_LEEWAY_SECONDS = 60.0
_HTTP_TIMEOUT_SECONDS = 10.0


class OidcError(Exception):
    """The provider exchange or provisioning failed; fail closed."""


class OidcDiscoveryError(OidcError):
    """The discovery document could not be fetched or trusted."""


class OidcTokenError(OidcError):
    """The token/userinfo exchange failed."""


class InvalidIdTokenError(OidcError):
    """An id_token failed signature or claims validation."""


@dataclass(frozen=True)
class OidcDiscoveryDoc:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    userinfo_endpoint: str | None
    metadata: dict[str, Any]


def _require_httpx(error: type[OidcError]) -> Any:
    """Import httpx lazily, or raise the caller's coded OidcError.

    httpx is a declared runtime dependency (the OIDC provider calls in
    this module need it in shipped --no-dev images), so the lazy import
    is not about availability in a correctly installed deployment. It
    remains as fail-closed defense for broken/partial installs: with
    OIDC enabled but httpx absent, the caller's OidcError subclass
    propagates to the route's coded 502 (never a boot crash, never
    silent success).
    """
    try:
        import httpx
    except ImportError as exc:
        raise error("OIDC provider calls need httpx, absent in this deployment") from exc
    return httpx


def _make_http_client() -> httpx.AsyncClient:
    """Build the provider HTTP client (test seam: monkeypatched in tests)."""
    return _require_httpx(OidcError).AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def new_pkce_pair() -> tuple[str, str]:
    """A PKCE (verifier, S256 challenge) pair."""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def encode_state_cookie(payload: Mapping[str, str], secret: bytes, *, now: float) -> str:
    """Sign a state-cookie payload ({state, verifier, nonce, next}) with exp."""
    body: dict[str, Any] = {**payload, "exp": int(now) + STATE_MAX_AGE_SECONDS}
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    signature = hmac.new(secret, raw, hashlib.sha256).hexdigest()
    return f"{_b64url(raw)}.{signature}"


def decode_state_cookie(value: str, secret: bytes, *, now: float) -> dict[str, Any] | None:
    """Verify signature and expiry; None for any malformed/expired cookie."""
    encoded, separator, signature = value.partition(".")
    if not separator or not encoded or not signature:
        return None
    try:
        raw = _b64url_decode(encoded)
    except ValueError:
        return None
    expected = hmac.new(secret, raw, hashlib.sha256).hexdigest()
    # Non-ASCII signature: coded rejection (None -> caller's 400), not the
    # TypeError compare_digest raises on non-ASCII str. Expected hex is
    # always ASCII, so the constant-time compare runs for legitimate input.
    if not signature.isascii() or not hmac.compare_digest(signature, expected):
        return None
    try:
        body: Any = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    exp = body.get("exp")
    if not isinstance(exp, int) or isinstance(exp, bool) or now >= exp:
        return None
    return body


async def _get_json(
    url: str,
    error: type[OidcError],
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """GET url as a JSON object, or raise the given OidcError subclass."""
    http = _require_httpx(error)
    try:
        async with _make_http_client() as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            parsed: Any = response.json()
    except (http.HTTPError, ValueError) as exc:
        raise error(f"request to {url} failed: {exc}") from exc
    if not isinstance(parsed, dict):
        raise error(f"non-object JSON from {url}")
    return parsed


async def fetch_discovery(issuer_url: str) -> OidcDiscoveryDoc:
    """Fetch and issuer-validate the discovery document.

    No caching in the pilot: each login/callback fetches fresh documents
    and keys, so rotation and test isolation need no invalidation logic.
    Login volume is human-paced, so this is not a load concern.
    """
    issuer = issuer_url.rstrip("/")
    url = f"{issuer}/.well-known/openid-configuration"
    metadata = await _get_json(url, OidcDiscoveryError)
    doc_issuer = metadata.get("issuer")
    if not isinstance(doc_issuer, str) or doc_issuer.rstrip("/") != issuer:
        raise OidcDiscoveryError("discovery issuer does not match the configured issuer")
    endpoints: dict[str, str] = {}
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        value = metadata.get(key)
        if not isinstance(value, str) or not value:
            raise OidcDiscoveryError(f"discovery document is missing {key}")
        endpoints[key] = value
    userinfo = metadata.get("userinfo_endpoint")
    supported = metadata.get("id_token_signing_alg_values_supported")
    if isinstance(supported, list) and not (set(ALLOWED_ID_TOKEN_ALGS) & set(supported)):
        raise OidcDiscoveryError("discovery offers no allowed id_token signing algorithm")
    return OidcDiscoveryDoc(
        issuer=doc_issuer.rstrip("/"),
        authorization_endpoint=endpoints["authorization_endpoint"],
        token_endpoint=endpoints["token_endpoint"],
        jwks_uri=endpoints["jwks_uri"],
        userinfo_endpoint=userinfo if isinstance(userinfo, str) and userinfo else None,
        metadata=metadata,
    )


def build_authorize_url(
    doc: OidcDiscoveryDoc,
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    nonce: str,
    challenge: str,
) -> str:
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{doc.authorization_endpoint}?{urlencode(params)}"


async def exchange_code(
    doc: OidcDiscoveryDoc,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
) -> dict[str, Any]:
    """Exchange the authorization code (client secret stays server-side)."""
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret
    http = _require_httpx(OidcTokenError)
    try:
        async with _make_http_client() as client:
            response = await client.post(doc.token_endpoint, data=form)
            response.raise_for_status()
            parsed: Any = response.json()
    except (http.HTTPError, ValueError) as exc:
        raise OidcTokenError(f"token exchange failed: {exc}") from exc
    if not isinstance(parsed, dict) or parsed.get("error"):
        raise OidcTokenError("token endpoint returned an error response")
    return parsed


async def fetch_jwks(doc: OidcDiscoveryDoc) -> dict[str, Any]:
    """Fetch the issuer JWKS document named by discovery."""
    jwks = await _get_json(doc.jwks_uri, OidcTokenError)
    if not isinstance(jwks.get("keys"), list) or not jwks["keys"]:
        raise OidcTokenError("JWKS document has no keys")
    return jwks


async def fetch_userinfo(doc: OidcDiscoveryDoc, access_token: str) -> dict[str, Any]:
    """Fetch userinfo claims with the access token (display data only)."""
    if doc.userinfo_endpoint is None:
        raise OidcTokenError("provider has no userinfo endpoint")
    return await _get_json(
        doc.userinfo_endpoint,
        OidcTokenError,
        headers={"Authorization": f"Bearer {access_token}"},
    )


def _numeric_claim(claims: Mapping[str, Any], name: str) -> float | None:
    value = claims.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def validate_id_token(
    token: str,
    *,
    jwks: dict[str, Any],
    issuer_url: str,
    audience: str,
    expected_nonce: str,
    now: float,
) -> dict[str, Any]:
    """Verify signature (JWKS, RS256-family) and claims; return the claims.

    now is injected (epoch seconds) so tests need no wall-clock sleeps;
    a 60s leeway absorbs ordinary issuer/client clock skew.
    """
    header_segment, separator, _rest = token.partition(".")
    if not separator or not header_segment:
        raise InvalidIdTokenError("malformed id_token")
    try:
        header: Any = json.loads(_b64url_decode(header_segment))
    except ValueError as exc:
        raise InvalidIdTokenError("malformed id_token header") from exc
    if not isinstance(header, dict):
        raise InvalidIdTokenError("malformed id_token header")
    alg = header.get("alg")
    if alg not in ALLOWED_ID_TOKEN_ALGS:
        raise InvalidIdTokenError("id_token algorithm is not allowed")
    try:
        key_set = KeySet.import_key_set(jwks)  # type: ignore[arg-type]
        decoded = jose_jwt.decode(token, key_set, algorithms=sorted(ALLOWED_ID_TOKEN_ALGS))
    except (JoseError, ValueError, TypeError, KeyError) as exc:
        raise InvalidIdTokenError(f"id_token signature verification failed: {exc}") from exc
    claims: dict[str, Any] = dict(decoded.claims)

    iss = claims.get("iss")
    if not isinstance(iss, str) or iss.rstrip("/") != issuer_url.rstrip("/"):
        raise InvalidIdTokenError("id_token issuer mismatch")
    aud = claims.get("aud")
    if isinstance(aud, str):
        audiences = [aud]
    elif isinstance(aud, list) and all(isinstance(item, str) for item in aud):
        audiences = list(aud)
    else:
        raise InvalidIdTokenError("id_token has no usable aud claim")
    if audience not in audiences:
        raise InvalidIdTokenError("id_token audience mismatch")
    # OIDC Core 3.1.3.7: with multiple audiences, or whenever an azp
    # claim is present, the authorized presenter must be this client.
    if len(audiences) > 1 or "azp" in claims:
        if claims.get("azp") != audience:
            raise InvalidIdTokenError("id_token azp mismatch")
    exp = _numeric_claim(claims, "exp")
    if exp is None or now > exp + _CLAIM_LEEWAY_SECONDS:
        raise InvalidIdTokenError("id_token is expired or has no exp")
    nbf = _numeric_claim(claims, "nbf")
    if nbf is not None and now + _CLAIM_LEEWAY_SECONDS < nbf:
        raise InvalidIdTokenError("id_token is not yet valid")
    iat = _numeric_claim(claims, "iat")
    if iat is not None and iat > now + _CLAIM_LEEWAY_SECONDS:
        raise InvalidIdTokenError("id_token was issued in the future")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise InvalidIdTokenError("id_token has no subject")
    nonce = claims.get("nonce")
    # isascii() guards: a non-ASCII nonce claim (attacker/issuer-shaped
    # input) must fail closed as InvalidIdTokenError (caller's 502),
    # never raise compare_digest's TypeError into a 500. Our own nonce
    # is token_urlsafe ASCII, so the constant-time path is unchanged.
    if (
        not expected_nonce
        or not isinstance(nonce, str)
        or not nonce.isascii()
        or not expected_nonce.isascii()
        or not hmac.compare_digest(nonce, expected_nonce)
    ):
        raise InvalidIdTokenError("id_token nonce mismatch")
    return claims


def _claim_text(claims: Mapping[str, Any], key: str) -> str:
    value = claims.get(key)
    return value.strip() if isinstance(value, str) else ""


async def _username_taken(db: AsyncSession, username: str) -> bool:
    found = await db.scalar(select(User.id).where(User.username == username))
    return found is not None


async def _unique_username(db: AsyncSession, base: str, sub: str) -> str:
    """First free username for base, suffixed deterministically on clash."""
    if not await _username_taken(db, base):
        return base
    suffix_chars = "".join(char for char in sub if char.isalnum())[:8] or "user"
    stem = base[: 150 - len(suffix_chars) - 1]
    candidate = f"{stem}-{suffix_chars}"
    counter = 2
    while await _username_taken(db, candidate):
        extra = f"-{counter}"
        candidate = f"{stem[: 150 - len(suffix_chars) - len(extra) - 1]}-{suffix_chars}{extra}"
        counter += 1
    return candidate


async def find_or_create_oidc_user(db: AsyncSession, claims: Mapping[str, Any]) -> User:
    """Resolve validated claims to a user by subject; provision if new.

    Phase-1 rules (DP5): identity is sub only; an unknown subject is
    always a new account, never linked to a password account by email.
    New users are plain accounts: no password, never instance admin, no
    memberships, and every role/group claim is ignored. Existing users
    are returned untouched (claims never mutate username/email/flags).
    The caller owns the outer transaction commit.
    """
    sub = _claim_text(claims, "sub")
    if not sub or len(sub) > 255:
        raise OidcError("id_token subject is missing or too long")
    existing = await db.scalar(select(User).where(User.oidc_subject == sub))
    if existing is not None:
        return existing

    base = _claim_text(claims, "preferred_username")
    email = _claim_text(claims, "email")
    if not base and email:
        base = email.split("@", 1)[0].strip()
    username = await _unique_username(db, (base or "user")[:150], sub)

    usable_email: str | None = None
    if email and len(email) <= 320 and "@" in email:
        clash = await db.scalar(select(User.id).where(User.email == email))
        if clash is None:
            usable_email = email

    display_name = _claim_text(claims, "name")[:150] or username
    user = User(
        username=username,
        email=usable_email,
        display_name=display_name,
        password_hash=None,
        oidc_subject=sub,
        is_instance_admin=False,
        is_disabled=False,
    )
    try:
        async with db.begin_nested():
            db.add(user)
            await db.flush()
    except IntegrityError:
        winner = await db.scalar(select(User).where(User.oidc_subject == sub))
        if winner is None:
            raise OidcError("provisioning subject collided with another account") from None
        return winner
    return user
