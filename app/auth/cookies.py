"""One attribute set for every auth cookie in the app.

The CSRF and session cookies differ only in HttpOnly (the SPA must read the
CSRF token) and lifetime; path, SameSite and the Secure decision are shared
here so the two modules cannot drift.
"""

from __future__ import annotations

from typing import Literal

from app.auth.net import cookie_secure_for
from app.auth.protocols import RequestLike
from app.config import Settings

SameSite = Literal["lax", "strict", "none"]


def auth_cookie_args(
    request: RequestLike,
    *,
    max_age: int,
    httponly: bool,
    samesite: SameSite = "lax",
) -> dict[str, object]:
    """Keyword arguments for an auth cookie on *request*'s response."""
    settings: Settings = getattr(request.app.state, "settings", None) or Settings()
    return {
        "path": "/",
        "max_age": max_age,
        "httponly": httponly,
        "secure": cookie_secure_for(request, settings),
        "samesite": samesite,
    }
