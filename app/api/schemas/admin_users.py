"""Instance-admin user-management models."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.api.schemas.common import Name150, PasswordValue


class AdminUserCreate(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    display_name: Name150
    password: PasswordValue
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None = None
    is_instance_admin: bool = False


class AdminUserPatch(BaseModel):
    display_name: Name150 | None = None
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None = None
    is_disabled: bool | None = None
    is_instance_admin: bool | None = None


class AdminResetPasswordCreate(BaseModel):
    password: PasswordValue
