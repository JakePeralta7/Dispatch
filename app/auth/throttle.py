"""In-process login throttling by source IP: 5 failures, 60s lockout."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

MAX_FAILURES = 5
LOCKOUT_SECONDS = 60.0
DEFAULT_MAX_TRACKED_KEYS = 1024


class LoginThrottle:
    """Consecutive-failure counter with a timed lockout, keyed by client IP.

    Single-process state (the deployment is single-replica); a restart
    clears it, which is acceptable because the lockout is a speed bump on
    top of Argon2 verification, not the only barrier. Keys are validated
    IP strings from `client_ip`; storage is opportunistically pruned of
    expired entries whenever it grows past `max_tracked_keys`, so the
    dicts stay bounded without a background sweeper.
    """

    def __init__(
        self,
        *,
        now: Callable[[], float] = time.monotonic,
        max_tracked_keys: int = DEFAULT_MAX_TRACKED_KEYS,
    ) -> None:
        self._now = now
        self._max_tracked_keys = max_tracked_keys
        self._lock = threading.Lock()
        self._failures: dict[str, int] = {}
        self._failure_at: dict[str, float] = {}
        self._locked_until: dict[str, float] = {}

    def tracked_count(self) -> int:
        """Number of keys currently tracked (observability/tests)."""
        with self._lock:
            return len(self._failures) + len(self._locked_until)

    def _forget(self, key: str) -> None:
        self._failures.pop(key, None)
        self._failure_at.pop(key, None)
        self._locked_until.pop(key, None)

    def _prune_expired(self) -> None:
        now = self._now()
        for key, until in list(self._locked_until.items()):
            if until <= now:
                self._forget(key)
        for key, at in list(self._failure_at.items()):
            if key not in self._locked_until and now - at >= LOCKOUT_SECONDS:
                self._forget(key)

    def _maybe_prune(self) -> None:
        if len(self._failures) + len(self._locked_until) > self._max_tracked_keys:
            self._prune_expired()

    def is_locked(self, key: str) -> bool:
        with self._lock:
            self._maybe_prune()
            until = self._locked_until.get(key)
            if until is None:
                return False
            if self._now() < until:
                return True
            self._forget(key)
            return False

    def record_failure(self, key: str) -> None:
        with self._lock:
            self._maybe_prune()
            if self._locked_until.get(key, 0.0) > self._now():
                return
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            self._failure_at[key] = self._now()
            if count >= MAX_FAILURES:
                self._locked_until[key] = self._now() + LOCKOUT_SECONDS

    def record_success(self, key: str) -> None:
        with self._lock:
            self._forget(key)

    def reset(self, key: str | None = None) -> None:
        """Clear one key, or every key when *key* is None (tests/ops)."""
        with self._lock:
            if key is None:
                self._failures.clear()
                self._failure_at.clear()
                self._locked_until.clear()
            else:
                self._forget(key)
