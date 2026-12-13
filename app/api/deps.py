"""Authentication dependency seam consumed by every business route.

Task 4 deliberately ships the seam, not an implementation: ``get_current_user``
raises 501 until Task 6 installs the session-cookie (and later Bearer) lookup.
Tests override it through ``app.dependency_overrides`` with the ``authed_client``
fixture, so the signature and the :class:`CurrentUser` shape are frozen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import AppError
from app.models import Session, User


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """The authenticated caller, with the login session when there is one."""

    user: User
    session: Session | None = None


async def get_current_user() -> CurrentUser:
    """Return the authenticated caller (Task 6 replaces this stub)."""
    raise AppError("not_implemented", "Authentication is not implemented yet", 501)


async def require_instance_admin(
    current: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """Gate for instance-wide administration (real check lands with Task 6)."""
    raise AppError("not_implemented", "Instance administration is not implemented yet", 501)


#: Route parameter aliases: one dependency spelling for every business router.
DbSession = Annotated[AsyncSession, Depends(get_session)]
Caller = Annotated[CurrentUser, Depends(get_current_user)]
