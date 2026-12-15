"""Session-auth models (login, CSRF, password change)."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.schemas.common import PasswordValue


class CsrfRead(BaseModel):
    csrf_token: str


class OidcConfigRead(BaseModel):
    """Public single-sign-on probe for the login page (no sensitive data)."""

    enabled: bool


class LoginCreate(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    password: PasswordValue


class ChangePasswordCreate(BaseModel):
    current_password: PasswordValue
    new_password: PasswordValue
