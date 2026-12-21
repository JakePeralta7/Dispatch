"""MFA management and the login challenge (TOTP + recovery codes).

Every route here is session-only: API tokens are refused for the whole
``/auth/mfa`` prefix (app.auth.tokens), so a stolen token can neither enroll
nor disable a second factor. Mutating routes are CSRF-guarded by middleware.

The challenge endpoint is reachable by a half-authenticated session whose
``mfa_verified_at`` is NULL (app.auth.deps allows only MFA management,
logout and CSRF in that state; everything else answers 401). Failures are
throttled by user+source and are written to the security audit log before
the error is raised.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.api.deps import Caller, DbSession
from app.auth.deps import CurrentUser, load_user_locked
from app.auth.net import client_ip
from app.auth.passwords import verify_password
from app.auth.sessions import mark_mfa_verified, revoke_user_sessions
from app.auth.throttle import LoginThrottle
from app.config import Settings
from app.errors import AppError, conflict
from app.models import Session, utcnow
from app.schemas.security import (
    MfaChallengeResult,
    MfaCodeConfirm,
    MfaDisableRequest,
    MfaEnrollmentRead,
    MfaEnrollmentResult,
    MfaPasswordConfirm,
    MfaStatusRead,
    RecoveryCodesRead,
)
from app.schemas.users import user_read
from app.services import mfa as mfa_service
from app.services import security_audit

router = APIRouter(tags=["mfa"])


def _settings(request: Request) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


def _throttle(request: Request) -> LoginThrottle:
    throttle: LoginThrottle | None = getattr(request.app.state, "login_throttle", None)
    if throttle is None:
        throttle = LoginThrottle()
        request.app.state.login_throttle = throttle
    return throttle


def _source(request: Request) -> str:
    return client_ip(request, _settings(request))


def _require_session(current: CurrentUser) -> Session:
    if current.auth_method != "session" or current.session is None:
        raise AppError("scope_forbidden", "API tokens cannot call this endpoint.", 403)
    return current.session


def _reject_pending_challenge(session: Session) -> None:
    """A login waiting for its second factor may only call the challenge."""
    if session.mfa_verified_at is None and not session.mfa_setup_required:
        raise AppError("mfa_required", "Enter your authentication code to continue.", 403)


@router.get("/auth/mfa", response_model=MfaStatusRead)
async def mfa_status(current: Caller, db: DbSession, request: Request) -> MfaStatusRead:
    """Sanitized MFA state of the caller's session (never the secret)."""
    session = _require_session(current)
    state = await mfa_service.state(
        db,
        current.user,
        _settings(request),
        session_mfa_verified=session.mfa_verified_at is not None,
        session_setup_required=session.mfa_setup_required,
    )
    return MfaStatusRead(
        enabled=state.enabled,
        required=state.required,
        setup_required=state.setup_required,
        pending_challenge=state.pending_challenge,
        grace_expires_at=state.grace_expires_at,
        recovery_codes_remaining=state.recovery_codes_remaining,
    )


@router.post("/auth/mfa/enroll", response_model=MfaEnrollmentRead)
async def enroll_mfa(current: Caller, db: DbSession, request: Request) -> MfaEnrollmentRead:
    """Start TOTP enrollment: one-shot secret + otpauth provisioning URI."""
    _reject_pending_challenge(_require_session(current))
    secret, uri = await mfa_service.start_enrollment(db, current.user, _settings(request))
    await security_audit.record_security_event(
        db,
        security_audit.MFA_ENROLL,
        "info",
        user_id=current.user.id,
        actor_id=current.user.id,
        request=request,
    )
    await db.commit()
    return MfaEnrollmentRead(secret=secret, provisioning_uri=uri)


@router.post("/auth/mfa/enroll/verify", response_model=MfaEnrollmentResult)
async def verify_enrollment(
    payload: MfaCodeConfirm, current: Caller, db: DbSession, request: Request
) -> MfaEnrollmentResult:
    """Confirm the first code, enable MFA and return recovery codes once."""
    session = _require_session(current)
    codes = await mfa_service.verify_enrollment(
        db, current.user, payload.code, _settings(request), utcnow()
    )
    await mark_mfa_verified(db, session)
    await revoke_user_sessions(db, current.user.id, except_session_id=session.id)
    await security_audit.record_security_event(
        db,
        security_audit.MFA_ENABLE,
        "success",
        user_id=current.user.id,
        actor_id=current.user.id,
        request=request,
    )
    await db.commit()
    return MfaEnrollmentResult(enabled=True, recovery_codes=codes)


@router.post("/auth/mfa/challenge", response_model=MfaChallengeResult)
async def mfa_challenge(
    payload: MfaCodeConfirm, current: Caller, db: DbSession, request: Request
) -> MfaChallengeResult:
    """Complete a pending login with a TOTP or recovery code."""
    session = _require_session(current)
    if session.mfa_verified_at is not None:
        raise conflict("mfa_not_pending", "This session is already verified.")
    throttle = _throttle(request)
    key = f"mfa-challenge:{current.user.id}:{_source(request)}"
    user_id = current.user.id
    if throttle.is_locked(key):
        await security_audit.record_security_event(
            db,
            security_audit.MFA_CHALLENGE,
            "denied",
            user_id=user_id,
            request=request,
            detail={"reason": "locked_out"},
            commit=True,
        )
        raise AppError("too_many_attempts", "Too many attempts. Try again in a minute.", 429)
    try:
        method = await mfa_service.verify_challenge(
            db, current.user, payload.code, _settings(request), utcnow()
        )
    except AppError as error:
        throttle.record_failure(key)
        await db.rollback()
        await security_audit.record_security_event(
            db,
            security_audit.MFA_CHALLENGE,
            "failure",
            user_id=user_id,
            request=request,
            detail={"reason": error.code},
            commit=True,
        )
        raise
    throttle.record_success(key)
    await mark_mfa_verified(db, session)
    remaining = await mfa_service.recovery_codes_remaining(db, user_id)
    await security_audit.record_security_event(
        db,
        security_audit.MFA_CHALLENGE,
        "success",
        user_id=user_id,
        actor_id=user_id,
        request=request,
        detail={"method": method},
    )
    await db.commit()
    return MfaChallengeResult(
        user=user_read(current.user), method=method, recovery_codes_remaining=remaining
    )


@router.post("/auth/mfa/disable", status_code=204)
async def disable_mfa(
    payload: MfaDisableRequest, current: Caller, db: DbSession, request: Request
) -> Response:
    """Turn MFA off after re-authenticating with password + a current code."""
    session = _require_session(current)
    _reject_pending_challenge(session)
    user = await load_user_locked(db, user_id=current.user.id)
    if user is None or user.password_hash is None:
        raise AppError("invalid_credentials", "Invalid username or password.", 401)
    if not verify_password(user.password_hash, payload.password):
        await security_audit.record_security_event(
            db,
            security_audit.MFA_DISABLE,
            "failure",
            user_id=user.id,
            request=request,
            detail={"reason": "invalid_password"},
            commit=True,
        )
        raise AppError("invalid_credentials", "Invalid username or password.", 401)
    throttle = _throttle(request)
    key = f"mfa-disable:{user.id}:{_source(request)}"
    if throttle.is_locked(key):
        raise AppError("too_many_attempts", "Too many attempts. Try again in a minute.", 429)
    try:
        method = await mfa_service.verify_challenge(
            db, user, payload.code, _settings(request), utcnow()
        )
    except AppError as error:
        throttle.record_failure(key)
        await db.rollback()
        await security_audit.record_security_event(
            db,
            security_audit.MFA_DISABLE,
            "failure",
            user_id=user.id,
            request=request,
            detail={"reason": error.code},
            commit=True,
        )
        raise
    throttle.record_success(key)
    await mfa_service.disable(db, user.id, keep_grace=True)
    await revoke_user_sessions(db, user.id, except_session_id=session.id)
    await security_audit.record_security_event(
        db,
        security_audit.MFA_DISABLE,
        "success",
        user_id=user.id,
        actor_id=user.id,
        request=request,
        detail={"method": method},
    )
    await db.commit()
    return Response(status_code=204)


@router.post("/auth/mfa/recovery-codes", response_model=RecoveryCodesRead)
async def regenerate_recovery_codes(
    payload: MfaPasswordConfirm, current: Caller, db: DbSession, request: Request
) -> RecoveryCodesRead:
    """Replace every recovery code (the old set stops working immediately)."""
    _reject_pending_challenge(_require_session(current))
    user = await load_user_locked(db, user_id=current.user.id)
    if user is None or user.password_hash is None:
        raise AppError("invalid_credentials", "Invalid username or password.", 401)
    if not verify_password(user.password_hash, payload.password):
        await security_audit.record_security_event(
            db,
            security_audit.MFA_RECOVERY_REGENERATE,
            "failure",
            user_id=user.id,
            request=request,
            detail={"reason": "invalid_password"},
            commit=True,
        )
        raise AppError("invalid_credentials", "Invalid username or password.", 401)
    codes = await mfa_service.regenerate_recovery_codes(db, user, _settings(request))
    await security_audit.record_security_event(
        db,
        security_audit.MFA_RECOVERY_REGENERATE,
        "success",
        user_id=user.id,
        actor_id=user.id,
        request=request,
    )
    await db.commit()
    return RecoveryCodesRead(recovery_codes=codes)
