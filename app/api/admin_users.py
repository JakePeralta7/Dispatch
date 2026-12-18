"""Instance-admin user management (instance admins only).

Every route is parse -> service -> serialize; the rules live in
`app.services.admin_users`.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import DbSession, InstanceAdminCaller
from app.schemas.admin_users import AdminResetPasswordCreate, AdminUserCreate, AdminUserPatch
from app.schemas.common import Items
from app.schemas.users import UserRead
from app.services import admin_users

router = APIRouter(tags=["admin"])


@router.get("/admin/users", response_model=Items[UserRead])
async def list_users(db: DbSession, current: InstanceAdminCaller) -> Items[UserRead]:
    return await admin_users.list_users(db)


@router.post("/admin/users", response_model=UserRead, status_code=201)
async def create_user(
    payload: AdminUserCreate, db: DbSession, current: InstanceAdminCaller
) -> UserRead:
    return await admin_users.create_user(db, payload)


@router.patch("/admin/users/{user_id}", response_model=UserRead)
async def patch_user(
    user_id: int,
    payload: AdminUserPatch,
    db: DbSession,
    current: InstanceAdminCaller,
) -> UserRead:
    return await admin_users.patch_user(db, user_id, payload)


@router.post("/admin/users/{user_id}/reset-password", response_model=UserRead)
async def reset_password(
    user_id: int,
    payload: AdminResetPasswordCreate,
    db: DbSession,
    current: InstanceAdminCaller,
) -> UserRead:
    return await admin_users.reset_password(db, user_id, payload, current)
