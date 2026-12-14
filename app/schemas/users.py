"""User summary and account read models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.models import User


class UserRef(BaseModel):
    id: int
    username: str
    display_name: str


class UserRead(BaseModel):
    id: int
    username: str
    email: str | None
    display_name: str
    is_instance_admin: bool
    is_disabled: bool
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


def user_ref(user: User) -> UserRef:
    return UserRef(id=user.id, username=user.username, display_name=user.display_name)


def user_read(user: User) -> UserRead:
    return UserRead(
        id=user.id,
        username=user.username,
        email=user.email,
        display_name=user.display_name,
        is_instance_admin=user.is_instance_admin,
        is_disabled=user.is_disabled,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )
