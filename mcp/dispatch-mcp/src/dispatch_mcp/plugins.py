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

import re

from dispatch_client.plugins.base import Plugin, PluginChain, PluginSlot, RequestContext

from dispatch_mcp import runtime
from dispatch_mcp.multipart import multipart_boundary

READ_ONLY_GUARD_ID = "read_only_guard"
MULTIPART_CONTENT_TYPE_ID = "multipart_content_type"

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
# Explicit exception for the non-mutating automation preview: the Dispatch
# API serves it as POST /automation-rules/{rule_id}/dry-run (validates and
# scores, writes nothing). Every other non-safe method stays refused in
# read-only mode.
READ_ONLY_SAFE_POST_OPERATIONS = frozenset({"automation_rules.dry_run"})
_DRY_RUN_PATH = re.compile(r"^/automation-rules/[1-9][0-9]*/dry-run$")


def is_read_only_safe_request(*, method: str, path: str, operation_id: str | None = None) -> bool:
    """Return whether a request is safe to send while read-only.

    Safe HTTP methods always pass. The only non-GET allowed is the explicit
    non-mutating automation dry-run POST; anything else is refused closed.
    """
    verb = method.upper()
    if verb in _SAFE_METHODS:
        return True
    if verb != "POST":
        return False
    return operation_id in READ_ONLY_SAFE_POST_OPERATIONS or bool(_DRY_RUN_PATH.fullmatch(path))


class ReadOnlyGuard(Plugin):
    """Refuse write requests at the client seam while the process is read-only.

    It raises :class:`dispatch_mcp.runtime.DispatchMcpError` (``READ_ONLY``)
    through ``runtime.ensure_writes_allowed``; the chain wraps plugin failures
    in ``PluginError`` and the facade unwraps the original coded error.
    Only the HTTP-safe methods plus the explicit non-mutating automation
    dry-run POST (see ``READ_ONLY_SAFE_POST_OPERATIONS``) are sent.
    """

    id = READ_ONLY_GUARD_ID
    slot = PluginSlot.OBSERVABILITY
    protected = False
    best_effort = False

    def before_request(self, ctx: RequestContext) -> None:
        if not is_read_only_safe_request(
            method=ctx.method,
            path=ctx.path,
            operation_id=getattr(ctx.operation, "id", None),
        ):
            runtime.ensure_writes_allowed()


class MultipartContentType(Plugin):
    """Send raw multipart bodies with their multipart Content-Type.

    The import helper encodes the body (boundary included) before calling the
    shared client, which sends bytes but defaults the header to
    application/json. Reading the boundary back off a complete multipart body
    keeps the shared client's request signatures unchanged; anything that is
    not valid multipart (ordinary bytes included) keeps the default header.
    """

    id = MULTIPART_CONTENT_TYPE_ID
    slot = PluginSlot.OBSERVABILITY
    protected = False
    best_effort = False

    def before_request(self, ctx: RequestContext) -> None:
        body = ctx.body.get()
        if not isinstance(body, bytes):
            return
        boundary = multipart_boundary(body)
        if boundary is None:
            return
        ctx.headers.set("Content-Type", f"multipart/form-data; boundary={boundary}")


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
    "READ_ONLY_SAFE_POST_OPERATIONS",
    "ReadOnlyGuard",
    "consumer_plugins",
    "is_read_only_safe_request",
]
