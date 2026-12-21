"""Password-reset and invitation email flows (E06 primitives for E24).

Both flows share one safe token discipline: a 32-byte URL-safe bearer is
emailed to the user, only its SHA-256 is stored, rows are single-use and
expire, and redemption locks the token row before touching the user row. The
request endpoint always answers the same 202 body (no account enumeration)
and is speed-bumped by the in-process throttle.

Invitations are deliberately narrow: an admin can invite a user who has no
password yet (SSO-only or freshly provisioned). A user who already has a
password must use the reset flow, so a stale invitation can never become a
password-takeover path.
"""

from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, Request
from sqlalchemy import func, or_, select

from app.api.deps import DbSession, InstanceAdminCaller
from app.auth.deps import load_user_locked
from app.auth.net import client_ip
from app.auth.passwords import hash_password, validate_password_policy
from app.auth.sessions import revoke_user_sessions
from app.auth.throttle import LoginThrottle
from app.config import Settings
from app.errors import AppError, conflict, validation_error
from app.models import User
from app.schemas.password_reset import (
    ActionStatus,
    InvitationAccept,
    InvitationSendResult,
    PasswordResetConfirm,
    PasswordResetRequest,
)
from app.services import security_audit
from app.services.email import EmailSendError, enqueue_email
from app.services.email_templates import render_email
from app.services.guests import record_guest_acceptance
from app.services.notification_preferences import (
    INVITATION_TTL,
    PASSWORD_RESET_TTL,
    consume_action_token,
    issue_action_token,
    redeem_action_token,
)

router = APIRouter(tags=["auth"])

logger = logging.getLogger("dispatch.auth.email")


def _settings(request: Request) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


def _throttle(request: Request) -> LoginThrottle:
    throttle: LoginThrottle | None = getattr(request.app.state, "login_throttle", None)
    if throttle is None:
        throttle = LoginThrottle()
        request.app.state.login_throttle = throttle
    return throttle


def _invalid_token() -> AppError:
    return AppError(
        "invalid_email_token",
        "This link is invalid or has expired. Request a new one.",
        400,
    )


def _link(settings: Settings, path: str, token: str) -> str:
    """Fragment link: the token never reaches the server in a URL or Referer."""
    base = settings.public_base_url.strip().rstrip("/")
    return f"{base}{path}#token={quote(token)}"


@router.post("/auth/password-reset/request", response_model=ActionStatus, status_code=202)
async def request_password_reset(
    payload: PasswordResetRequest, db: DbSession, request: Request
) -> ActionStatus:
    """Queue a reset email for an existing account; always the same answer."""
    settings = _settings(request)
    throttle = _throttle(request)
    key = f"password-reset:{client_ip(request, settings)}"
    if throttle.is_locked(key):
        return ActionStatus(status="accepted")
    # Every request counts against the speed bump (not just unknown users).
    throttle.record_failure(key)
    needle = payload.username_or_email.strip().lower()
    user = await db.scalar(
        select(User).where(
            or_(
                func.lower(User.username) == needle,
                func.lower(User.email) == needle,
            )
        )
    )
    if user is not None and not user.is_disabled and user.email and settings.email_configured:
        token, expires_at = await issue_action_token(
            db, user_id=user.id, purpose="password_reset", ttl=PASSWORD_RESET_TTL
        )
        rendered = render_email(
            "password_reset",
            {
                "reset_url": _link(settings, "/reset-password", token),
                "expires_at": expires_at.strftime("%Y-%m-%d %H:%M UTC"),
            },
        )
        try:
            await enqueue_email(
                db,
                to_address=user.email,
                rendered=rendered,
                user_id=user.id,
                max_attempts=settings.scheduler_max_attempts,
            )
        except EmailSendError:
            # Malformed stored address: keep the generic answer instead of a
            # 500 that would both break the request and leak account state.
            logger.warning("password reset email not queued for user %s: invalid address", user.id)
    await security_audit.record_security_event(
        db,
        security_audit.AUTH_PASSWORD_RESET_REQUEST,
        "info",
        user_id=user.id if user is not None else None,
        request=request,
        detail={"matched": user is not None},
    )
    await db.commit()
    return ActionStatus(status="accepted")


@router.post("/auth/password-reset/confirm", response_model=ActionStatus)
async def confirm_password_reset(payload: PasswordResetConfirm, db: DbSession) -> ActionStatus:
    """Redeem a reset token, set the password and revoke every session."""
    token_row = await redeem_action_token(db, token=payload.token, purpose="password_reset")
    if token_row is None:
        raise _invalid_token()
    user = await load_user_locked(db, user_id=token_row.user_id)
    if user is None or user.is_disabled:
        raise _invalid_token()
    validate_password_policy(payload.new_password, username=user.username, email=user.email)
    user.password_hash = hash_password(payload.new_password)
    await revoke_user_sessions(db, user.id)
    consume_action_token(token_row)
    await security_audit.record_security_event(
        db,
        security_audit.AUTH_PASSWORD_RESET,
        "success",
        user_id=user.id,
        detail={"sessions_revoked": True},
    )
    await db.commit()
    return ActionStatus(status="password_updated")


@router.post("/auth/invitation/accept", response_model=ActionStatus)
async def accept_invitation(payload: InvitationAccept, db: DbSession) -> ActionStatus:
    """Set the first password for an invited (passwordless) account."""
    token_row = await redeem_action_token(db, token=payload.token, purpose="invitation")
    if token_row is None:
        raise _invalid_token()
    user = await load_user_locked(db, user_id=token_row.user_id)
    if user is None or user.is_disabled:
        raise _invalid_token()
    if user.password_hash is not None:
        raise conflict(
            "invitation_not_applicable",
            "This account already has a password. Use the password reset flow instead.",
        )
    validate_password_policy(payload.password, username=user.username, email=user.email)
    user.password_hash = hash_password(payload.password)
    consume_action_token(token_row)
    await security_audit.record_security_event(
        db,
        security_audit.AUTH_INVITATION_ACCEPT,
        "success",
        user_id=user.id,
    )
    # A guest invited into workspaces gets one guest.accept row per workspace,
    # so external-collaborator onboarding is visible next to the invite.
    await record_guest_acceptance(db, user.id)
    await db.commit()
    return ActionStatus(status="password_set")


@router.post("/admin/users/{user_id}/invitation", response_model=InvitationSendResult)
async def send_invitation(
    user_id: int, db: DbSession, request: Request, current: InstanceAdminCaller
) -> InvitationSendResult:
    """Queue an invitation email for a passwordless user (admin only)."""
    settings = _settings(request)
    if not settings.email_configured:
        raise AppError(
            "email_not_configured",
            "Email is not enabled or SMTP is not configured.",
            409,
        )
    user = await load_user_locked(db, user_id=user_id)
    if user is None:
        from app.errors import not_found

        raise not_found("User")
    if user.is_disabled:
        raise conflict("account_disabled", "This account is disabled.")
    if user.password_hash is not None:
        raise conflict(
            "user_has_password",
            "This user already has a password. Use the password reset flow instead.",
        )
    if not user.email:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "email",
            "The user has no email address.",
        )
    token, expires_at = await issue_action_token(
        db, user_id=user.id, purpose="invitation", ttl=INVITATION_TTL
    )
    rendered = render_email(
        "invitation",
        {
            "invitation_url": _link(settings, "/accept-invitation", token),
            "expires_at": expires_at.strftime("%Y-%m-%d %H:%M UTC"),
        },
    )
    try:
        await enqueue_email(
            db,
            to_address=user.email,
            rendered=rendered,
            user_id=user.id,
            max_attempts=settings.scheduler_max_attempts,
        )
    except EmailSendError:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "email",
            "The user's stored email address is not a valid recipient.",
        ) from None
    await security_audit.record_security_event(
        db,
        security_audit.AUTH_INVITATION_SEND,
        "success",
        user_id=user.id,
        actor_id=current.user.id,
        request=request,
    )
    await db.commit()
    return InvitationSendResult(sent=True, expires_at=expires_at)
