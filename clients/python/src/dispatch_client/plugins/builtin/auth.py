"""Protected bearer-token injection."""

from __future__ import annotations

from typing import Any, cast

from pydantic import SecretStr
from quoin_client.errors import ConfigurationError as _QuoinConfigurationError
from quoin_client.plugins.builtin.auth import AuthPlugin as _QuoinAuthPlugin

from ...errors import ConfigurationError
from ..base import Plugin, PluginSlot, RequestContext

__all__ = ["AuthPlugin"]


class AuthPlugin(Plugin):
    """Inject ``Authorization: Bearer <token>`` exactly once per request."""

    id = "auth"
    slot = PluginSlot.AUTH
    protected = True

    def __init__(self, token: SecretStr) -> None:
        try:
            self._impl = _QuoinAuthPlugin(token)
        except _QuoinConfigurationError as exc:
            raise ConfigurationError(str(exc)) from exc

    def before_request(self, ctx: RequestContext) -> None:
        try:
            self._impl.before_request(cast(Any, ctx))
        except _QuoinConfigurationError as exc:
            raise ConfigurationError(str(exc)) from exc

    def __repr__(self) -> str:
        return repr(self._impl)
