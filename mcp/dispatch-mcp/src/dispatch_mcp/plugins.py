"""Consumer plugins for the dispatch-client backed facade.

``ReadOnlyGuard`` is the client-seam half of the read-only gate: tool
registration already hides write tools, and this plugin refuses any non-safe
method that still reaches the client. It is declared required with
``PluginChain.build(required={"read_only_guard"})`` so removing it is a
configuration error instead of a silent loss of the gate.

``MultipartContentType`` restores the multipart Content-Type (including the
boundary) for raw multipart bodies, which the shared client would otherwise
send as application/json.

This module imports ``dispatch_client`` at module level; the facade always
builds the dispatch-client backend, so the plugin chain is the only read-only
gate at the client seam.
"""

from __future__ import annotations

from dispatch_client.plugins.base import Plugin, PluginChain, PluginSlot, RequestContext

from dispatch_mcp import runtime

READ_ONLY_GUARD_ID = "read_only_guard"
MULTIPART_CONTENT_TYPE_ID = "multipart_content_type"

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
_MULTIPART_PREFIX = b"--"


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


class MultipartContentType(Plugin):
    """Send raw multipart bodies with their multipart Content-Type.

    The import helper encodes the body (boundary included) before calling the
    shared client, which sends bytes but defaults the header to
    application/json. Reading the boundary back off the body keeps the shared
    client's request signatures unchanged.
    """

    id = MULTIPART_CONTENT_TYPE_ID
    slot = PluginSlot.OBSERVABILITY
    protected = False
    best_effort = False

    def before_request(self, ctx: RequestContext) -> None:
        body = ctx.body.get()
        if not isinstance(body, bytes) or not body.startswith(_MULTIPART_PREFIX):
            return
        boundary = body.split(b"\r\n", 1)[0][len(_MULTIPART_PREFIX) :]
        if not boundary:
            raise ValueError("multipart body has an empty boundary")
        ctx.headers.set("Content-Type", f"multipart/form-data; boundary={boundary.decode('ascii')}")


def consumer_plugins() -> tuple[Plugin, ...]:
    """The consumer plugin list, validated against the required set."""
    chain = PluginChain.build(
        [ReadOnlyGuard(), MultipartContentType()],
        required=frozenset({READ_ONLY_GUARD_ID}),
    )
    return chain.plugins


__all__ = [
    "MULTIPART_CONTENT_TYPE_ID",
    "MultipartContentType",
    "READ_ONLY_GUARD_ID",
    "ReadOnlyGuard",
    "consumer_plugins",
]
