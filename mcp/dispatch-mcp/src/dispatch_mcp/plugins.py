"""Consumer plugins for the dispatch-client backed facade.

``ReadOnlyGuard`` is the client-seam half of the read-only gate: tool
registration already hides write tools, and this plugin refuses any non-safe
method that still reaches the client. It is declared required with
``PluginChain.build(required={"read_only_guard"})`` so removing it is a
configuration error instead of a silent loss of the gate.

This module imports ``dispatch_client`` at module level and is therefore only
imported when the facade builds the dispatch-client backend. The legacy httpx
fallback enforces the same gate inside ``dispatch_mcp.client`` and never
imports it.
"""

from __future__ import annotations

from dispatch_client.plugins.base import Plugin, PluginChain, PluginSlot, RequestContext

from dispatch_mcp import runtime

READ_ONLY_GUARD_ID = "read_only_guard"

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


class ReadOnlyGuard(Plugin):
    """Refuse write requests at the client seam while the process is read-only.

    It raises :class:`dispatch_mcp.runtime.DispatchMcpError` (``READ_ONLY``)
    through ``runtime.ensure_writes_allowed``; the chain wraps plugin failures
    in ``PluginError`` and the facade unwraps the original coded error.
    """

    id = READ_ONLY_GUARD_ID
    slot = PluginSlot.OBSERVABILITY
    protected = False
    best_effort = False

    def before_request(self, ctx: RequestContext) -> None:
        if ctx.method.upper() not in _SAFE_METHODS:
            runtime.ensure_writes_allowed()


def consumer_plugins() -> tuple[Plugin, ...]:
    """The consumer plugin list, validated against the required set."""
    guard = ReadOnlyGuard()
    PluginChain.build([guard], required=frozenset({READ_ONLY_GUARD_ID}))
    return (guard,)


__all__ = ["READ_ONLY_GUARD_ID", "ReadOnlyGuard", "consumer_plugins"]
