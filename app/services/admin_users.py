"""Instance-admin user management: listing, creation, patching and resets.

This module owns the SQL, locks, password policy/hashing, uniqueness checks,
the last-admin guard and session revocation that used to live inline in the
admin users router; the router now only translates HTTP requests/responses.
The last-admin decision is a pure helper (`effective_admin`,
`would_remove_last_admin`) so the invariant is testable without a database.

Lock order for auth-flag changes is fixed: the setup advisory lock first,
then the target row `FOR UPDATE` (fresh post-lock state). Login never takes
the advisory lock, so no lock-order cycle exists.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import CurrentUser, load_user_locked
from app.auth.passwords import hash_password, validate_password_policy
from app.auth.protocols import RequestLike
from app.auth.sessions import revoke_user_sessions
from app.auth.setup import acquire_setup_lock
from app.errors import conflict, not_found
from app.models import User
from app.schemas.admin_users import AdminResetPasswordCreate, AdminUserCreate, AdminUserPatch
from app.schemas.common import Items
from app.schemas.users import UserRead, user_read
from app.services import mfa as mfa_service
from app.services import security_audit
from app.services import users as user_service


def effective_admin(*, is_instance_admin: bool, is_disabled: bool) -> bool:
    """Whether an account is an active instance admin right now."""
    return is_instance_admin and not is_disabled


def would_remove_last_admin(
    *,
    target_is_admin: bool,
    target_is_disabled: bool,
    new_is_admin: bool,
    new_is_disabled: bool,
    other_effective_admins: int,
) -> bool:
    """Whether a patch would leave the instance without an active admin."""
    return (
        effective_admin(is_instance_admin=target_is_admin, is_disabled=target_is_disabled)
        and not effective_admin(is_instance_admin=new_is_admin, is_disabled=new_is_disabled)
        and other_effective_admins == 0
    )


async def _other_effective_admin_count(db: AsyncSession, exclude_user_id: int) -> int:
    stmt = select(func.count(User.id)).where(
        User.is_instance_admin.is_(True),
        User.is_disabled.is_(False),
        User.id != exclude_user_id,
    )
    return int(await db.scalar(stmt) or 0)


async def _load_user(db: AsyncSession, user_id: int) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise not_found("User")
    return user


async def _load_user_locked(db: AsyncSession, user_id: int) -> User:
    """Load *user_id* FOR UPDATE (fresh post-lock state) for mutations."""
    user = await load_user_locked(db, user_id=user_id)
    if user is None:
        raise not_found("User")
    return user


async def list_users(db: AsyncSession) -> Items[UserRead]:
    users = (await db.scalars(select(User).order_by(User.display_name, User.username))).all()
    return Items(items=[user_read(user) for user in users])


async def create_user(db: AsyncSession, payload: AdminUserCreate) -> UserRead:
    try:
        user = await user_service.create_user(
            db,
            username=payload.username,
            display_name=payload.display_name,
            email=payload.email,
            password=payload.password,
            is_instance_admin=payload.is_instance_admin,
        )
    except user_service.UsernameTakenError:
        raise conflict("username_taken", "That username is already in use.") from None
    except user_service.EmailTakenError:
        raise conflict("email_taken", "That email is already in use.") from None
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("username_taken", "That username is already in use.") from None
    return user_read(user)


async def patch_user(db: AsyncSession, user_id: int, payload: AdminUserPatch) -> UserRead:
    data = payload.model_dump(exclude_unset=True)
    auth_fields_changing = "is_instance_admin" in data or "is_disabled" in data
    if auth_fields_changing:
        # Last-admin TOCTOU guard: the setup advisory lock serialises every
        # admin-flag mutation (bootstrap/CLI take it too), then the target
        # row lock serialises against login/reset.
        await acquire_setup_lock(db)
        target = await _load_user_locked(db, user_id)
    else:
        target = await _load_user(db, user_id)

    new_is_admin = (
        payload.is_instance_admin
        if payload.is_instance_admin is not None
        else target.is_instance_admin
    )
    new_is_disabled = payload.is_disabled if payload.is_disabled is not None else target.is_disabled
    if effective_admin(
        is_instance_admin=target.is_instance_admin, is_disabled=target.is_disabled
    ) and not effective_admin(is_instance_admin=new_is_admin, is_disabled=new_is_disabled):
        other_admins = await _other_effective_admin_count(db, target.id)
        if would_remove_last_admin(
            target_is_admin=target.is_instance_admin,
            target_is_disabled=target.is_disabled,
            new_is_admin=new_is_admin,
            new_is_disabled=new_is_disabled,
            other_effective_admins=other_admins,
        ):
            raise conflict("last_admin", "An instance must keep at least one active admin.")

    if "email" in data and payload.email is not None:
        clash = await db.scalar(
            select(User.id).where(User.email == payload.email, User.id != target.id)
        )
        if clash is not None:
            raise conflict("email_taken", "That email is already in use.")

    if "display_name" in data and payload.display_name is not None:
        target.display_name = payload.display_name
    if "email" in data:
        target.email = payload.email
    if "is_instance_admin" in data and payload.is_instance_admin is not None:
        target.is_instance_admin = payload.is_instance_admin
    if "is_disabled" in data and payload.is_disabled is not None:
        target.is_disabled = payload.is_disabled

    if target.is_disabled:
        # Disabled accounts lose every live session in the same transaction
        # as the flag change (the auth dependency also rejects them).
        await revoke_user_sessions(db, target.id)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("email_taken", "That email is already in use.") from None
    return user_read(target)


async def reset_password(
    db: AsyncSession,
    user_id: int,
    payload: AdminResetPasswordCreate,
    actor: CurrentUser,
) -> UserRead:
    # Lock the target row before mutating the hash/revoking sessions so a
    # racing login cannot mint a session against the old password.
    target = await _load_user_locked(db, user_id)
    validate_password_policy(payload.password, username=target.username, email=target.email)
    target.password_hash = hash_password(payload.password)
    except_session_id = (
        actor.session.id if actor.session is not None and actor.user.id == target.id else None
    )
    await revoke_user_sessions(db, target.id, except_session_id=except_session_id)
    await db.commit()
    return user_read(target)


async def reset_mfa(db: AsyncSession, user_id: int) -> None:
    """Break-glass: remove a user's MFA and every session, then commit.

    The instance admin is the recovery path for a lost authenticator and
    recovery codes; revoking sessions forces a fresh login afterwards.
    """
    target = await _load_user_locked(db, user_id)
    await mfa_service.disable(db, target.id)
    await revoke_user_sessions(db, target.id)
    await db.commit()


async def record_admin_action(
    db: AsyncSession,
    *,
    event_type: str,
    request: RequestLike,
    user_id: int | None,
    actor_id: int,
    detail: dict[str, object] | None = None,
) -> None:
    """Append the security event for a completed admin action and commit.

    Kept here so the router stays a translation layer (no SQL/commit in
    app/api/admin_users.py); the domain services own their own commits and
    this records the audit trail in a second short transaction.
    """
    await security_audit.record_security_event(
        db,
        event_type,
        "success",
        user_id=user_id,
        actor_id=actor_id,
        request=request,
        detail=detail,
    )
    await db.commit()
