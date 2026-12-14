"""Instance-admin user management (instance admins only)."""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, InstanceAdminCaller
from app.api.errors import conflict, not_found
from app.api.schemas.admin_users import AdminResetPasswordCreate, AdminUserCreate, AdminUserPatch
from app.api.schemas.common import Items
from app.api.schemas.users import UserRead, user_read
from app.auth.deps import load_user_locked
from app.auth.passwords import hash_password, validate_password_policy
from app.auth.sessions import revoke_user_sessions
from app.auth.setup import acquire_setup_lock
from app.models import User

router = APIRouter(tags=["admin"])


async def _other_effective_admin_count(db: DbSession, exclude_user_id: int) -> int:
    stmt = select(func.count(User.id)).where(
        User.is_instance_admin.is_(True),
        User.is_disabled.is_(False),
        User.id != exclude_user_id,
    )
    return int(await db.scalar(stmt) or 0)


async def _load_user(db: DbSession, user_id: int) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise not_found("User")
    return user


async def _load_user_locked(db: DbSession, user_id: int) -> User:
    """Load *user_id* FOR UPDATE (fresh post-lock state) for mutations."""
    user = await load_user_locked(db, user_id=user_id)
    if user is None:
        raise not_found("User")
    return user


@router.get("/admin/users", response_model=Items[UserRead])
async def list_users(db: DbSession, current: InstanceAdminCaller) -> Items[UserRead]:
    users = (await db.scalars(select(User).order_by(User.display_name, User.username))).all()
    return Items(items=[user_read(user) for user in users])


@router.post("/admin/users", response_model=UserRead, status_code=201)
async def create_user(
    payload: AdminUserCreate, db: DbSession, current: InstanceAdminCaller
) -> UserRead:
    validate_password_policy(payload.password, username=payload.username, email=payload.email)
    if await db.scalar(select(User.id).where(User.username == payload.username)) is not None:
        raise conflict("username_taken", "That username is already in use.")
    if payload.email is not None and (
        await db.scalar(select(User.id).where(User.email == payload.email)) is not None
    ):
        raise conflict("email_taken", "That email is already in use.")
    user = User(
        username=payload.username,
        email=payload.email,
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        is_instance_admin=payload.is_instance_admin,
        is_disabled=False,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("username_taken", "That username is already in use.") from None
    return user_read(user)


@router.patch("/admin/users/{user_id}", response_model=UserRead)
async def patch_user(
    user_id: int,
    payload: AdminUserPatch,
    db: DbSession,
    current: InstanceAdminCaller,
) -> UserRead:
    data = payload.model_dump(exclude_unset=True)
    auth_fields_changing = "is_instance_admin" in data or "is_disabled" in data
    if auth_fields_changing:
        # Last-admin TOCTOU guard: the setup advisory lock serialises every
        # admin-flag mutation (bootstrap/CLI take it too), then the target
        # row lock serialises against login/reset. Login never takes the
        # advisory lock, so no lock-order cycle exists.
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
    was_effective_admin = target.is_instance_admin and not target.is_disabled
    will_be_effective_admin = new_is_admin and not new_is_disabled
    if was_effective_admin and not will_be_effective_admin:
        if await _other_effective_admin_count(db, target.id) == 0:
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


@router.post("/admin/users/{user_id}/reset-password", response_model=UserRead)
async def reset_password(
    user_id: int,
    payload: AdminResetPasswordCreate,
    db: DbSession,
    current: InstanceAdminCaller,
) -> UserRead:
    # Lock the target row before mutating the hash/revoking sessions so a
    # racing login cannot mint a session against the old password.
    target = await _load_user_locked(db, user_id)
    validate_password_policy(payload.password, username=target.username, email=target.email)
    target.password_hash = hash_password(payload.password)
    except_session_id = (
        current.session.id if current.session is not None and current.user.id == target.id else None
    )
    await revoke_user_sessions(db, target.id, except_session_id=except_session_id)
    await db.commit()
    return user_read(target)
