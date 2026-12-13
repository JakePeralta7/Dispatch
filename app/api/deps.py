"""Authentication dependency seam consumed by every business route.

The implementation lives in app.auth.deps (Task 6); this module re-exports
it so existing imports and the dependency_overrides[get_current_user] test
seam keep their exact object identity.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import CurrentUser, get_current_user, require_instance_admin
from app.db import get_session

__all__ = [
    "Caller",
    "CurrentUser",
    "DbSession",
    "get_current_user",
    "require_instance_admin",
    "InstanceAdminCaller",
]

#: Route parameter aliases: one dependency spelling for every business router.
DbSession = Annotated[AsyncSession, Depends(get_session)]
Caller = Annotated[CurrentUser, Depends(get_current_user)]
InstanceAdminCaller = Annotated[CurrentUser, Depends(require_instance_admin)]
