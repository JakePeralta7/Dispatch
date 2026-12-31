"""Protected URL guard: origin pinning and private-network blocking."""

from __future__ import annotations

from typing import Any, cast

from quoin_client.errors import ConfigurationError as _QuoinConfigurationError
from quoin_client.plugins.builtin.url_guard import UrlGuardPlugin as _QuoinUrlGuardPlugin

from ...errors import ConfigurationError
from ..base import Plugin, PluginSlot, RequestContext

__all__ = ["UrlGuardPlugin"]


class UrlGuardPlugin(Plugin):
    """Pin every request to the configured origin and refuse non-public hosts."""

    id = "url_guard"
    slot = PluginSlot.SECURITY
    protected = True

    def __init__(
        self,
        base_url: str,
        *,
        allow_private_network: bool = False,
        resolver=None,
        cache_ttl: float = 0.0,
        **kwargs,
    ) -> None:
        try:
            self._impl = _QuoinUrlGuardPlugin(
                base_url,
                allow_private_network=allow_private_network,
                resolver=resolver,
                cache_ttl=cache_ttl,
                **kwargs,
            )
        except _QuoinConfigurationError as exc:
            raise ConfigurationError(str(exc)) from exc

    def before_request(self, ctx: RequestContext) -> None:
        try:
            self._impl.before_request(cast(Any, ctx))
        except _QuoinConfigurationError as exc:
            raise ConfigurationError(str(exc)) from exc

    async def before_request_async(self, ctx: RequestContext) -> None:
        try:
            await self._impl.before_request_async(cast(Any, ctx))
        except _QuoinConfigurationError as exc:
            raise ConfigurationError(str(exc)) from exc

    def validate_url(self, url: str) -> None:
        try:
            self._impl.validate_url(url)
        except _QuoinConfigurationError as exc:
            raise ConfigurationError(str(exc)) from exc

    async def validate_url_async(self, url: str) -> None:
        try:
            await self._impl.validate_url_async(url)
        except _QuoinConfigurationError as exc:
            raise ConfigurationError(str(exc)) from exc
