"""Plugin layer: ordered, fail-closed hooks around every request.

The protocol, contexts and chain live in :mod:`dispatch_client.plugins.base`;
the built-in plugins live in :mod:`dispatch_client.plugins.builtin`.
"""

from .base import (
    ErrorContext,
    Plugin,
    PluginChain,
    PluginIssue,
    PluginSlot,
    RequestContext,
    ResponseContext,
)

__all__ = [
    "ErrorContext",
    "Plugin",
    "PluginChain",
    "PluginIssue",
    "PluginSlot",
    "RequestContext",
    "ResponseContext",
]
