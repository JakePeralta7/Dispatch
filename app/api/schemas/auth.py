"""Session-auth models (login, CSRF, password change)."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.api.schemas.common import PasswordValue


class CsrfRead(BaseModel):
    csrf_token: str


class LoginCreate(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    password: PasswordValue


class ChangePasswordCreate(BaseModel):
    current_password: PasswordValue
    new_password: PasswordValue
