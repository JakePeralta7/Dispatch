"""Idempotency-key injection for operations that accept it.

Dispatch treats ``Idempotency-Key`` as optional on task creation (v4 §4.5.A):
the key is forwarded when the caller supplies one, and is validated against the
documented 1-255 character syntax. An operation that cannot accept a key
rejects one instead of silently dropping it, and an operation that *requires*
a key (a future ``IdempotencySupport`` value) fails closed when it is missing.
"""

from __future__ import annotations

from ...errors import ConfigurationError
from ..base import Plugin, PluginSlot, RequestContext

__all__ = ["IdempotencyPlugin"]

_MAX_KEY_LENGTH = 255

#: IdempotencySupport currently declares only NONE/OPTIONAL; an operation that
#: must carry a key declares the string "required" and is enforced here without
#: changing the enum.
_REQUIRED = "required"


class IdempotencyPlugin(Plugin):
    """Inject ``Idempotency-Key`` when supplied and enforce required keys."""

    id = "idempotency"
    slot = PluginSlot.IDEMPOTENCY

    def before_request(self, ctx: RequestContext) -> None:
        key = ctx.idempotency_key
        idempotency = str(ctx.operation.idempotency)
        if key is not None:
            if not isinstance(key, str) or not 1 <= len(key) <= _MAX_KEY_LENGTH:
                raise ConfigurationError(
                    f"Idempotency-Key must be a string of 1-{_MAX_KEY_LENGTH} characters"
                )
            if idempotency == "none":
                raise ConfigurationError(
                    f"operation {ctx.operation.id!r} does not accept an Idempotency-Key"
                )
            ctx.headers.set("Idempotency-Key", key)
            return
        if idempotency == _REQUIRED:
            raise ConfigurationError(f"operation {ctx.operation.id!r} requires an Idempotency-Key")
