"""Idempotency-key injection for operations that accept it."""

from __future__ import annotations

from typing import Any, cast

from quoin_client.errors import ConfigurationError as _QuoinConfigurationError
from quoin_client.plugins.builtin.idempotency import IdempotencyPlugin as _QuoinIdempotencyPlugin

from ...errors import ConfigurationError
from ..base import Plugin, PluginSlot, RequestContext

__all__ = ["IdempotencyPlugin"]


class IdempotencyPlugin(Plugin):
    """Inject ``Idempotency-Key`` when supplied and enforce required keys."""

    id = "idempotency"
    slot = PluginSlot.IDEMPOTENCY

    def __init__(self) -> None:
        self._impl = _QuoinIdempotencyPlugin()

    def before_request(self, ctx: RequestContext) -> None:
        try:
            self._impl.before_request(cast(Any, ctx))
        except _QuoinConfigurationError as exc:
            raise ConfigurationError(str(exc)) from exc
