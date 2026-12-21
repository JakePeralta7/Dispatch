"""Instance-admin user management (instance admins only).

Every route is parse -> service -> serialize; the rules live in
`app.services.admin_users`.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.api.deps import DbSession, InstanceAdminCaller
from app.schemas.admin_users import AdminResetPasswordCreate, AdminUserCreate, AdminUserPatch
from app.schemas.common import Items
from app.schemas.users import UserRead
from app.services import admin_users, security_audit

router = APIRouter(tags=["admin"])


@router.get("/admin/users", response_model=Items[UserRead])
async def list_users(db: DbSession, current: InstanceAdminCaller) -> Items[UserRead]:
    return await admin_users.list_users(db)


@router.post("/admin/users", response_model=UserRead, status_code=201)
async def create_user(
    payload: AdminUserCreate,
    db: DbSession,
    current: InstanceAdminCaller,
    request: Request,
) -> UserRead:
    user = await admin_users.create_user(db, payload)
    await security_audit.record_security_event(
        db,
        security_audit.ADMIN_USER_CREATE,
        "success",
        user_id=user.id,
        actor_id=current.user.id,
        request=request,
        detail={"username": user.username, "instance_admin": user.is_instance_admin},
    )
    await db.commit()
    return user


@router.patch("/admin/users/{user_id}", response_model=UserRead)
async def patch_user(
    user_id: int,
    payload: AdminUserPatch,
    db: DbSession,
    current: InstanceAdminCaller,
    request: Request,
) -> UserRead:
    user = await admin_users.patch_user(db, user_id, payload)
    await security_audit.record_security_event(
        db,
        security_audit.ADMIN_USER_UPDATE,
        "success",
        user_id=user.id,
        actor_id=current.user.id,
        request=request,
        detail={"changed": sorted(payload.model_dump(exclude_unset=True))},
    )
    await db.commit()
    return user


@router.post("/admin/users/{user_id}/reset-password", response_model=UserRead)
async def reset_password(
    user_id: int,
    payload: AdminResetPasswordCreate,
    db: DbSession,
    current: InstanceAdminCaller,
    request: Request,
) -> UserRead:
    user = await admin_users.reset_password(db, user_id, payload, current)
    await security_audit.record_security_event(
        db,
        security_audit.ADMIN_USER_PASSWORD_RESET,
        "success",
        user_id=user.id,
        actor_id=current.user.id,
        request=request,
    )
    await db.commit()
    return user


@router.post("/admin/users/{user_id}/mfa/reset", status_code=204)
async def reset_mfa(
    user_id: int,
    db: DbSession,
    current: InstanceAdminCaller,
    request: Request,
) -> Response:
    """Break-glass MFA reset for a user who lost their authenticator."""
    await admin_users.reset_mfa(db, user_id)
    await security_audit.record_security_event(
        db,
        security_audit.MFA_ADMIN_RESET,
        "success",
        user_id=user_id,
        actor_id=current.user.id,
        request=request,
    )
    await db.commit()
    return Response(status_code=204)
