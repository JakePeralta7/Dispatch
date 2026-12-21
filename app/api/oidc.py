"""Single sign-on routes: config probe, authorization redirect, callback.

The login redirect and callback are plain GETs: the signed state cookie
is the CSRF/PKCE binding for the callback hop, and on success the
callback establishes the exact same session + CSRF cookies as password
login (app.auth.sessions / app.auth.csrf), redirecting to the validated
post-login target. Logout stays local-only: the existing
POST /auth/logout revokes the Dispatch session; the issuer session is
untouched in phase 1 (no front/back-channel logout), so a later SSO
sign-in may complete without re-authenticating at the issuer.
"""

from __future__ import annotations

import hmac
import logging
import secrets
import threading
import time
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Request, Response

from app.api.deps import DbSession
from app.auth import oidc
from app.auth.csrf import csrf_secret, fresh_csrf_token_for_session, set_csrf_cookie
from app.auth.net import client_ip, cookie_secure_for
from app.auth.sessions import create_session, set_session_cookie
from app.config import Settings
from app.errors import AppError
from app.models import utcnow
from app.schemas.auth import OidcConfigRead
from app.services import mfa as mfa_service
from app.services import security_audit
from app.services import users as users_service

logger = logging.getLogger("dispatch.auth.oidc")

router = APIRouter(tags=["oidc-auth"])


def _settings(request: Request) -> Settings:
    settings: Settings | None = getattr(request.app.state, "settings", None)
    return settings if settings is not None else Settings()


def _not_configured() -> AppError:
    return AppError("oidc_not_configured", "Single sign-on is not configured.", 404)


class FailureAuditSampler:
    """At most one OIDC failure audit row per source IP per window.

    The callback is public: without coalescing, an attacker could grow
    ``security_event`` (and commit a row per request) simply by replaying
    ``?error=x`` or bogus states. One row per minute per source keeps genuine
    failure evidence while bounding the write amplification.
    """

    WINDOW_SECONDS = 60.0
    MAX_TRACKED_KEYS = 1024

    def __init__(self) -> None:
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        with self._lock:
            now = time.monotonic()
            if len(self._last) > self.MAX_TRACKED_KEYS:
                self._last = {
                    item: stamp
                    for item, stamp in self._last.items()
                    if now - stamp < self.WINDOW_SECONDS
                }
            last = self._last.get(key)
            if last is not None and now - last < self.WINDOW_SECONDS:
                return False
            self._last[key] = now
            return True


def _audit_sampler(request: Request) -> FailureAuditSampler:
    sampler: FailureAuditSampler | None = getattr(request.app.state, "oidc_audit_sampler", None)
    if sampler is None:
        sampler = FailureAuditSampler()
        request.app.state.oidc_audit_sampler = sampler
    return sampler


async def _audit_failure(
    db: DbSession,
    request: Request,
    reason: str,
    *,
    outcome: str = "failure",
    require_state_cookie: bool = False,
) -> None:
    """Record an OIDC failure without ever masking the original error.

    Early failures (provider error / missing code / bad state) are only
    meaningful when the browser actually presented a state cookie -- an
    anonymous request with no state context is noise -- and every failure is
    coalesced per source by :class:`FailureAuditSampler`.
    """
    if require_state_cookie and not request.cookies.get(oidc.OIDC_STATE_COOKIE):
        return
    source = client_ip(request, _settings(request))
    if not _audit_sampler(request).allow(source):
        return
    try:
        await security_audit.record_security_event(
            db,
            security_audit.AUTH_OIDC_LOGIN,
            outcome,
            request=request,
            detail={"reason": reason},
            commit=True,
        )
    except Exception:  # noqa: BLE001 - audit must not change the auth response
        await db.rollback()
        logger.exception("could not record OIDC failure audit event")


def post_login_location(next_target: str, decision: mfa_service.LoginMfaDecision) -> str:
    """Where the callback sends the browser after establishing a session.

    A pending second factor returns to the challenge page (carrying the
    validated next target); a post-grace setup requirement lands on the app,
    whose shell pins the user to the security page. Otherwise the original
    target is used unchanged.
    """
    if decision.challenge_required:
        return f"/login?mfa=1&next={quote(next_target, safe='')}"
    if decision.setup_required:
        return "/?mfa_setup=1"
    return next_target


def _validated_next(raw: str | None) -> str:
    """Mirror the web validateNextPath rules server-side ('/' fallback)."""
    if not raw or not raw.startswith("/") or raw.startswith("//") or raw.startswith("/\\"):
        return "/"
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc:
        return "/"
    if parts.path in {"/login", "/setup"} or parts.path.startswith("/api/v1/auth/oidc"):
        return "/"
    target = parts.path or "/"
    if parts.query:
        target += f"?{parts.query}"
    if parts.fragment:
        target += f"#{parts.fragment}"
    # Anything urlsplit left behind (it already strips tab/CR/LF, the
    # existing behavior): NUL/DEL/other C0 controls must never reach
    # the 302 Location header.
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in target):
        return "/"
    return target


@router.get("/auth/oidc/config", response_model=OidcConfigRead)
async def oidc_config(request: Request) -> OidcConfigRead:
    """Public probe: whether SSO is enabled (feeds the login-page button)."""
    return OidcConfigRead(enabled=_settings(request).oidc_configured)


@router.get("/auth/oidc/login")
async def oidc_login(request: Request, db: DbSession, next: str | None = None) -> Response:
    """Start the authorization-code flow: discovery, PKCE, state cookie."""
    settings = _settings(request)
    if not settings.oidc_configured:
        raise _not_configured()
    try:
        doc = await oidc.fetch_discovery(settings.oidc_issuer_url)
    except oidc.OidcDiscoveryError as exc:
        logger.warning("OIDC discovery failed: %s", exc)
        await _audit_failure(db, request, "discovery_failed")
        raise AppError("oidc_discovery_failed", "Single sign-on is unavailable.", 502) from exc
    verifier, challenge = oidc.new_pkce_pair()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    payload = {
        "state": state,
        "verifier": verifier,
        "nonce": nonce,
        "next": _validated_next(next),
    }
    cookie_value = oidc.encode_state_cookie(payload, csrf_secret(request), now=time.time())
    url = oidc.build_authorize_url(
        doc,
        client_id=settings.oidc_client_id,
        redirect_uri=settings.oidc_redirect_uri,
        state=state,
        nonce=nonce,
        challenge=challenge,
    )
    response = Response(status_code=302)
    response.headers["Location"] = url
    response.set_cookie(
        oidc.OIDC_STATE_COOKIE,
        cookie_value,
        path="/",
        max_age=oidc.STATE_MAX_AGE_SECONDS,
        httponly=True,
        secure=cookie_secure_for(request, settings),
        samesite="lax",
    )
    return response


@router.get("/auth/oidc/callback")
async def oidc_callback(
    request: Request,
    db: DbSession,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    """Validate the provider response and establish the normal session."""
    settings = _settings(request)
    if not settings.oidc_configured:
        raise _not_configured()
    if error:
        logger.warning("OIDC callback returned error: %s", error[:100])
        await _audit_failure(
            db, request, "provider_error", outcome="denied", require_state_cookie=True
        )
        raise AppError("oidc_error", "Single sign-on failed.", 400)
    if not code:
        await _audit_failure(
            db, request, "missing_code", outcome="denied", require_state_cookie=True
        )
        raise AppError("oidc_error", "Single sign-on failed.", 400)

    cookie_value = request.cookies.get(oidc.OIDC_STATE_COOKIE, "")
    state_data = (
        oidc.decode_state_cookie(cookie_value, csrf_secret(request), now=time.time())
        if cookie_value
        else None
    )
    stored_state = state_data.get("state") if state_data else None
    # isascii() guards precede compare_digest: it raises TypeError on
    # non-ASCII str, and attacker-supplied state must land on this coded
    # 400, never an unhandled 500. Legitimate states are token_urlsafe
    # ASCII, so the constant-time compare still runs for every real flow.
    if (
        state_data is None
        or not state
        or not isinstance(stored_state, str)
        or not state.isascii()
        or not stored_state.isascii()
        or not hmac.compare_digest(state, stored_state)
    ):
        await _audit_failure(
            db, request, "state_invalid", outcome="denied", require_state_cookie=True
        )
        raise AppError("oidc_state_invalid", "Single sign-on failed.", 400)
    verifier = state_data.get("verifier")
    nonce = state_data.get("nonce")
    if not isinstance(verifier, str) or not verifier or not isinstance(nonce, str) or not nonce:
        await _audit_failure(
            db, request, "state_invalid", outcome="denied", require_state_cookie=True
        )
        raise AppError("oidc_state_invalid", "Single sign-on failed.", 400)

    try:
        doc = await oidc.fetch_discovery(settings.oidc_issuer_url)
    except oidc.OidcDiscoveryError as exc:
        logger.warning("OIDC discovery failed: %s", exc)
        await _audit_failure(db, request, "discovery_failed")
        raise AppError("oidc_discovery_failed", "Single sign-on is unavailable.", 502) from exc
    try:
        token_data = await oidc.exchange_code(
            doc,
            code=code,
            code_verifier=verifier,
            redirect_uri=settings.oidc_redirect_uri,
            client_id=settings.oidc_client_id,
            client_secret=settings.oidc_client_secret.get_secret_value(),
        )
    except oidc.OidcTokenError as exc:
        logger.warning("OIDC token exchange failed: %s", exc)
        await _audit_failure(db, request, "exchange_failed")
        raise AppError("oidc_exchange_failed", "Single sign-on failed.", 502) from exc
    id_token = token_data.get("id_token")
    if not isinstance(id_token, str) or not id_token:
        await _audit_failure(db, request, "token_invalid")
        raise AppError("oidc_token_invalid", "Single sign-on failed.", 502)

    try:
        claims = await oidc.validate_id_token(
            id_token,
            doc,
            nonce=nonce,
            client_id=settings.oidc_client_id,
            now=time.time(),
        )
    except oidc.OidcTokenError as exc:
        logger.warning("OIDC JWKS fetch failed: %s", exc)
        await _audit_failure(db, request, "token_invalid")
        raise AppError("oidc_token_invalid", "Single sign-on failed.", 502) from exc
    except oidc.InvalidIdTokenError as exc:
        logger.warning("OIDC id_token validation failed: %s", exc)
        await _audit_failure(db, request, "token_invalid")
        raise AppError("oidc_token_invalid", "Single sign-on failed.", 502) from exc

    merged: dict[str, object] = dict(claims)
    access_token = token_data.get("access_token")
    if doc.userinfo_endpoint is not None and isinstance(access_token, str) and access_token:
        try:
            userinfo = await oidc.fetch_userinfo(doc, access_token)
        except oidc.OidcTokenError as exc:
            logger.warning("OIDC userinfo fetch failed: %s", exc)
            await _audit_failure(db, request, "userinfo_failed")
            raise AppError("oidc_userinfo_failed", "Single sign-on failed.", 502) from exc
        userinfo_sub = userinfo.get("sub")
        if userinfo_sub is not None and userinfo_sub != claims.get("sub"):
            logger.warning("OIDC userinfo subject does not match id_token subject")
            await _audit_failure(db, request, "subject_mismatch")
            raise AppError("oidc_token_invalid", "Single sign-on failed.", 502)
        for key, value in userinfo.items():
            merged.setdefault(key, value)

    try:
        user = await users_service.find_or_create_oidc_user(db, merged)
    except users_service.UserProvisioningError as exc:
        await db.rollback()
        logger.warning("OIDC provisioning failed: %s", exc)
        await _audit_failure(db, request, "provisioning_failed")
        raise AppError("oidc_provisioning_failed", "Single sign-on failed.", 502) from exc
    if user.is_disabled:
        disabled_user_id = user.id
        await db.rollback()
        await security_audit.record_security_event(
            db,
            security_audit.AUTH_OIDC_LOGIN,
            "denied",
            user_id=disabled_user_id,
            request=request,
            detail={"reason": "account_disabled"},
            commit=True,
        )
        raise AppError("account_disabled", "This account is disabled.", 403)

    now = utcnow()
    decision = await mfa_service.login_decision(db, user, settings, now)
    user.last_login_at = now
    _session_row, raw_token = await create_session(
        db,
        user,
        mfa_verified=not decision.challenge_required and not decision.setup_required,
        mfa_setup_required=decision.setup_required,
        ip_address=client_ip(request, settings),
        user_agent=request.headers.get("user-agent"),
    )
    await security_audit.record_security_event(
        db,
        security_audit.AUTH_OIDC_LOGIN,
        "success",
        user_id=user.id,
        actor_id=user.id,
        request=request,
        detail={
            "mfa": (
                "challenge"
                if decision.challenge_required
                else ("setup_required" if decision.setup_required else "none")
            )
        },
    )
    await db.commit()

    next_target = _validated_next(
        state_data.get("next") if isinstance(state_data.get("next"), str) else None
    )
    location = post_login_location(next_target, decision)
    response = Response(status_code=302)
    response.headers["Location"] = location
    set_session_cookie(response, request, raw_token)
    set_csrf_cookie(response, request, fresh_csrf_token_for_session(request, raw_token))
    response.set_cookie(
        oidc.OIDC_STATE_COOKIE,
        "",
        path="/",
        max_age=0,
        httponly=True,
        secure=cookie_secure_for(request, settings),
        samesite="lax",
    )
    return response
