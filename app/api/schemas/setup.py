"""First-boot setup models."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.api.schemas.common import Name150, PasswordValue


class SetupStatusRead(BaseModel):
    needs_admin: bool
    setup_completed: bool


class BootstrapCreate(BaseModel):
    setup_token: str
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    display_name: Name150
    password: PasswordValue
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None = None
