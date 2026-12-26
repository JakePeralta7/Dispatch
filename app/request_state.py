"""Shared request-scoped accessors for app.state runtime objects.

Routers and auth dependency code read the effective settings from
``request.app.state.settings`` (falling back to fresh defaults when the state
has not been populated, e.g. direct unit calls). Credential endpoints also
share one lazily created login throttle on ``request.app.state``. Both
patterns used to be copied into every module that needed them.
"""

from __future__ import annotations

from app.auth.protocols import RequestLike
from app.auth.throttle import LoginThrottle
from app.config import Settings


def settings_from_request(request: RequestLike) -> Settings:
    """The request's effective settings, or defaults when none are attached."""
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


def login_throttle_from_request(request: RequestLike) -> LoginThrottle:
    """The process-wide login throttle from app.state, created on first use."""
    throttle: LoginThrottle | None = getattr(request.app.state, "login_throttle", None)
    if throttle is None:
        throttle = LoginThrottle()
        request.app.state.login_throttle = throttle
    return throttle
