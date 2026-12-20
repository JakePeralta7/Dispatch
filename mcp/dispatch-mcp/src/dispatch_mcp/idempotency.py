"""In-process idempotency keys for create tools without API-side support.

Dispatch's task-creation endpoint accepts an `Idempotency-Key` header
(durable, server-side); the other create endpoints do not. For those, an
optional key is honoured here: the first successful result is cached per
`(tool, key)` and replayed for an identical retry, while a reused key with
different arguments is rejected.

The cache is deliberately process-local: it protects retries within one MCP
server lifetime, not across restarts, and it is bounded (LRU, per-entry TTL).
Concurrent calls with the same key are single-flight: one caller executes and
the others wait for its outcome (then replay the cached result, or retry if
the leader failed) instead of executing the create twice.

Replayed results carry `idempotency_replayed: true`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from dispatch_mcp import runtime

TTL_SECONDS = 7 * 24 * 60 * 60
MAX_ENTRIES = 512
MAX_KEY_LENGTH = 255
# A follower waits for the leader this long before giving up with CONFLICT.
INFLIGHT_WAIT_SECONDS = 120.0


@dataclass(slots=True)
class _Entry:
    fingerprint: str
    stored_at: float
    result: Any


@dataclass(slots=True)
class _Pending:
    fingerprint: str
    done: threading.Event


_lock = threading.Lock()
_entries: OrderedDict[tuple[str, str], _Entry] = OrderedDict()
_inflight: dict[tuple[str, str], _Pending] = {}

_MISSING = object()


def validate_key(key: str) -> None:
    """Reject an empty, blank or over-long key before it reaches a backend."""
    if not key.strip() or len(key) > MAX_KEY_LENGTH:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", f"idempotency_key must be 1-{MAX_KEY_LENGTH} non-blank characters"
        )


def _fingerprint(arguments: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(arguments), sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _expire(now: float) -> None:
    """Drop every expired entry (caller holds the lock).

    Entries move to the end on a hit for LRU eviction, so expiry must scan
    the whole cache instead of stopping at the first live entry.
    """
    expired = [slot for slot, entry in _entries.items() if now - entry.stored_at > TTL_SECONDS]
    for slot in expired:
        del _entries[slot]


def _reuse_error(tool: str) -> runtime.DispatchMcpError:
    return runtime.DispatchMcpError(
        "INVALID_INPUT",
        f"idempotency_key_reused: {tool} was already called with this key and different arguments",
    )


def _replay(result: Any) -> Any:
    replayed = copy.deepcopy(result)
    if isinstance(replayed, dict):
        replayed["idempotency_replayed"] = True
    return replayed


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
    - a concurrent identical call waits for the first one and then replays
      it (or retries if it failed), never executing the create twice;
    - a call still running past `INFLIGHT_WAIT_SECONDS` raises `CONFLICT`;
    - a failed call is not cached, so a retry runs again.
    """
    if key is None:
        return call()
    validate_key(key)
    slot = (tool, key)
    fingerprint = _fingerprint(arguments)

    while True:
        with _lock:
            now = time.time()
            _expire(now)
            entry = _entries.get(slot)
            if entry is not None:
                if entry.fingerprint != fingerprint:
                    raise _reuse_error(tool)
                _entries.move_to_end(slot)
                return cast(T, _replay(entry.result))
            pending = _inflight.get(slot)
            if pending is None:
                pending = _Pending(fingerprint, threading.Event())
                _inflight[slot] = pending
                leader = True
            else:
                if pending.fingerprint != fingerprint:
                    raise _reuse_error(tool)
                leader = False

        if leader:
            break
        if not pending.done.wait(INFLIGHT_WAIT_SECONDS):
            raise runtime.DispatchMcpError(
                "CONFLICT",
                f"idempotency_in_progress: another {tool} call with this key is still running; "
                "retry after it finishes",
            )
        # Woken: loop once more. A leader success is now cached (replayed);
        # a leader failure leaves no entry, so this caller may retry.

    try:
        result = call()
    except BaseException:
        with _lock:
            if _inflight.get(slot) is pending:
                del _inflight[slot]
            pending.done.set()
        raise
    with _lock:
        # Cache and release the followers in one critical section: there is
        # no window where the key looks neither cached nor in flight.
        _entries[slot] = _Entry(fingerprint, time.time(), copy.deepcopy(result))
        if _inflight.get(slot) is pending:
            del _inflight[slot]
        pending.done.set()
        while len(_entries) > MAX_ENTRIES:
            _entries.popitem(last=False)
    return result


def reset() -> None:
    """Clear the cache (tests)."""
    with _lock:
        _entries.clear()
        for pending in _inflight.values():
            pending.done.set()
        _inflight.clear()


__all__ = [
    "INFLIGHT_WAIT_SECONDS",
    "MAX_ENTRIES",
    "MAX_KEY_LENGTH",
    "TTL_SECONDS",
    "reset",
    "run",
    "validate_key",
]
