"""In-process idempotency keys for create tools without API-side support.

Dispatch's task-creation endpoint accepts an `Idempotency-Key` header
(durable, server-side); the other create endpoints do not. For those, an
optional key is honoured here: the first successful result is cached per
`(tool, key)` and replayed for an identical retry, while a reused key with
different arguments is rejected.

The cache is deliberately process-local: it protects retries within one MCP
server lifetime, not across restarts, and it is bounded (LRU, TTL). A
concurrent second call with the same key fails with `CONFLICT` instead of
blocking, so a stuck request can never wedge the server. Replayed results
carry `idempotency_replayed: true`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from typing import Any, cast

from dispatch_mcp import runtime

TTL_SECONDS = 7 * 24 * 60 * 60
MAX_ENTRIES = 512
MAX_KEY_LENGTH = 255

_lock = threading.Lock()
_entries: OrderedDict[tuple[str, str], tuple[str, float, Any]] = OrderedDict()
_inflight: set[tuple[str, str]] = set()


def validate_key(key: str) -> None:
    """Reject an empty or over-long key before it reaches a backend."""
    if not key or len(key) > MAX_KEY_LENGTH:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", f"idempotency_key must be 1-{MAX_KEY_LENGTH} characters"
        )


def _fingerprint(arguments: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(arguments), sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _expire(now: float) -> None:
    while _entries:
        slot, (_, stored_at, _) = next(iter(_entries.items()))
        if now - stored_at <= TTL_SECONDS:
            return
        del _entries[slot]


def _replay(result: Any) -> Any:
    if isinstance(result, dict):
        return {**result, "idempotency_replayed": True}
    return result


def run[T](
    tool: str,
    key: str | None,
    arguments: Mapping[str, Any],
    call: Callable[[], T],
) -> T:
    """Run `call`, replaying a cached result for a repeated key.

    Without a key this is a plain call. With a key:
    - a completed identical call returns the stored result (marked replayed);
    - the same key with different arguments raises `INVALID_INPUT`;
    - a still-running identical call raises `CONFLICT`;
    - a failed call is not cached, so a retry runs again.
    """
    if key is None:
        return call()
    validate_key(key)
    slot = (tool, key)
    fingerprint = _fingerprint(arguments)
    with _lock:
        _expire(time.time())
        entry = _entries.get(slot)
        if entry is not None:
            stored_fingerprint, _, result = entry
            if stored_fingerprint != fingerprint:
                raise runtime.DispatchMcpError(
                    "INVALID_INPUT",
                    f"idempotency_key_reused: {tool} was already called with this key and "
                    "different arguments",
                )
            _entries.move_to_end(slot)
            return cast(T, _replay(result))
        if slot in _inflight:
            raise runtime.DispatchMcpError(
                "CONFLICT",
                f"idempotency_in_progress: another {tool} call with this key is still running; "
                "retry after it finishes",
            )
        _inflight.add(slot)
    try:
        result = call()
    finally:
        with _lock:
            _inflight.discard(slot)
    with _lock:
        _entries[slot] = (fingerprint, time.time(), copy.deepcopy(result))
        while len(_entries) > MAX_ENTRIES:
            _entries.popitem(last=False)
    return result


def reset() -> None:
    """Clear the cache (tests)."""
    with _lock:
        _entries.clear()
        _inflight.clear()


__all__ = [
    "MAX_ENTRIES",
    "MAX_KEY_LENGTH",
    "TTL_SECONDS",
    "reset",
    "run",
    "validate_key",
]
