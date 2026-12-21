"""Login, logout, current-user, CSRF issuance, and password change."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.api.deps import Caller, DbSession
from app.auth.csrf import (
    clear_csrf_cookie,
    fresh_csrf_token,
    fresh_csrf_token_for_session,
    set_csrf_cookie,
)
from app.auth.deps import load_user_locked
from app.auth.net import client_ip
from app.auth.passwords import (
    dummy_password_hash,
    hash_password,
    validate_password_policy,
    verify_password,
)
from app.auth.sessions import (
    clear_session_cookie,
    create_session,
    revoke_session,
    revoke_user_sessions,
    set_session_cookie,
)
from app.auth.throttle import LoginThrottle
from app.config import Settings
from app.errors import AppError
from app.models import utcnow
from app.schemas.auth import ChangePasswordCreate, CsrfRead, LoginCreate, LoginRead
from app.schemas.users import UserRead, user_read
from app.services import mfa as mfa_service
from app.services import security_audit

router = APIRouter(tags=["auth"])


def _settings(request: Request) -> Settings:
    settings: Settings | None = getattr(request.app.state, "settings", None)
    return settings if settings is not None else Settings()


def _throttle(request: Request) -> LoginThrottle:
    throttle: LoginThrottle | None = getattr(request.app.state, "login_throttle", None)
    if throttle is None:
        throttle = LoginThrottle()
        request.app.state.login_throttle = throttle
    return throttle


def _invalid_credentials() -> AppError:
    return AppError("invalid_credentials", "Invalid username or password.", 401)


@router.get("/auth/csrf", response_model=CsrfRead)
async def get_csrf(request: Request, response: Response) -> CsrfRead:
    """Issue a fresh CSRF cookie (reachable pre-auth while fail-closed)."""
    token = fresh_csrf_token(request)
    set_csrf_cookie(response, request, token)
    return CsrfRead(csrf_token=token)


@router.post("/auth/login", response_model=LoginRead)
async def login(
    payload: LoginCreate, db: DbSession, request: Request, response: Response
) -> LoginRead:
    """Verify credentials (uniform 401) and start a session.

    Unknown users verify against a dummy hash so timing does not enumerate
    accounts; source-IP throttling locks out after repeated failures.
    """
    throttle = _throttle(request)
    source = client_ip(request, _settings(request))
    # Locked sources are refused before any Argon2 work: verifying while
    # locked would let an attacker keep paying the expensive hash as a
    # denial-of-service lever. Trade-off, accepted deliberately: the
    # locked branch answers faster than the unlocked unknown-user dummy
    # verify, so response timing can reveal lockout state (never account
    # existence -- the 401 body stays uniform). The dummy verify for
    # unknown users therefore runs only on the unlocked path below.
    if throttle.is_locked(source):
        await security_audit.record_security_event(
            db,
            security_audit.AUTH_LOGIN,
            "denied",
            request=request,
            detail={"reason": "locked_out"},
            commit=True,
        )
        raise _invalid_credentials()
    # Lock the user row before verifying: Argon2 takes long enough that an
    # unlocked verify could race a password reset/disable and mint a
    # session against the stale hash. Serialising verify under the row
    # lock closes that window; commit/rollback releases the lock.
    user = await load_user_locked(db, username=payload.username)
    # Single-sign-on-only accounts have no password_hash: they verify
    # against the dummy like unknown users, so password sign-in fails
    # with the same generic 401 (no enumeration difference).
    candidate_hash = (
        user.password_hash
        if user is not None and user.password_hash is not None
        else dummy_password_hash()
    )
    password_ok = verify_password(candidate_hash, payload.password)
    if user is None or not password_ok:
        throttle.record_failure(source)
        await security_audit.record_security_event(
            db,
            security_audit.AUTH_LOGIN,
            "failure",
            request=request,
            detail={"reason": "invalid_credentials", "username": payload.username},
            commit=True,
        )
        raise _invalid_credentials()
    if user.is_disabled:
        await security_audit.record_security_event(
            db,
            security_audit.AUTH_LOGIN,
            "denied",
            user_id=user.id,
            request=request,
            detail={"reason": "account_disabled"},
            commit=True,
        )
        raise AppError("account_disabled", "This account is disabled.", 403)

    throttle.record_success(source)
    now = utcnow()
    decision = await mfa_service.login_decision(db, user, _settings(request), now)
    user.last_login_at = now
    _session_row, raw_token = await create_session(
        db,
        user,
        mfa_verified=not decision.challenge_required,
        mfa_setup_required=decision.setup_required,
        ip_address=source,
        user_agent=request.headers.get("user-agent"),
    )
    await security_audit.record_security_event(
        db,
        security_audit.AUTH_LOGIN,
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

    set_session_cookie(response, request, raw_token)
    set_csrf_cookie(response, request, fresh_csrf_token_for_session(request, raw_token))
    if decision.challenge_required:
        return LoginRead(mfa_required=True)
    return LoginRead(
        user=user_read(user),
        mfa_setup_required=decision.setup_required,
        mfa_grace_expires_at=decision.grace_expires_at,
    )


@router.post("/auth/logout", status_code=204)
async def logout(current: Caller, db: DbSession, request: Request) -> Response:
    """Revoke the current session (if any) and clear both cookies."""
    if current.session is not None:
        await revoke_session(db, current.session)
        await security_audit.record_security_event(
            db,
            security_audit.AUTH_LOGOUT,
            "success",
            user_id=current.user.id,
            actor_id=current.user.id,
            request=request,
        )
        await db.commit()
    cleared = Response(status_code=204)
    clear_session_cookie(cleared, request)
    clear_csrf_cookie(cleared, request)
    return cleared


@router.get("/auth/me", response_model=UserRead)
async def me(current: Caller) -> UserRead:
    return user_read(current.user)


@router.post("/auth/change-password", response_model=UserRead)
async def change_password(
    payload: ChangePasswordCreate, current: Caller, db: DbSession
) -> UserRead:
    """Change own password; every other session of the user is revoked."""
    if current.auth_method != "session":
        raise AppError("scope_forbidden", "API tokens cannot call this endpoint.", 403)
    # Lock the row first so the verified hash cannot go stale mid-request
    # and a concurrent reset/login serialises behind this change.
    user = await load_user_locked(db, user_id=current.user.id)
    if user is None:
        raise _invalid_credentials()
    if user.password_hash is None:
        # SSO-only accounts have no current password to prove; issuing one
        # here would create a password path around the issuer. Fail
        # closed (an admin reset remains the break-glass provisioning
        # path). The caller is authenticated, so naming this is safe.
        raise AppError(
            "no_password_set",
            "This account signs in with single sign-on and has no password.",
            400,
        )
    if not verify_password(user.password_hash, payload.current_password):
        raise _invalid_credentials()
    validate_password_policy(payload.new_password, username=user.username, email=user.email)
    user.password_hash = hash_password(payload.new_password)
    await revoke_user_sessions(
        db,
        user.id,
        except_session_id=current.session.id if current.session is not None else None,
    )
    await security_audit.record_security_event(
        db,
        security_audit.AUTH_PASSWORD_CHANGE,
        "success",
        user_id=user.id,
        actor_id=user.id,
    )
    await db.commit()
    return user_read(user)
