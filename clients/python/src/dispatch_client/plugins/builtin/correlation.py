"""Request correlation: ``X-Request-ID`` and pass-through ``traceparent``."""

from __future__ import annotations

from typing import Any, cast

from quoin_client.plugins.builtin.correlation import (
    CorrelationPlugin as _QuoinCorrelationPlugin,
)
from quoin_client.plugins.builtin.correlation import is_valid_traceparent

from ..base import Plugin, PluginSlot, RequestContext

__all__ = ["CorrelationPlugin", "is_valid_traceparent"]


class CorrelationPlugin(Plugin):
    """Set ``X-Request-ID`` and propagate (never invent) ``traceparent``."""

    id = "correlation"
    slot = PluginSlot.CORRELATION

    def __init__(self, *, traceparent: str | None = None) -> None:
        self._impl = _QuoinCorrelationPlugin(traceparent=traceparent)

    def before_request(self, ctx: RequestContext) -> None:
        self._impl.before_request(cast(Any, ctx))
