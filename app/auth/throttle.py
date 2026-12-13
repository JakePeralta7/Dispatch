"""In-process login throttling by source IP: 5 failures, 60s lockout."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

MAX_FAILURES = 5
LOCKOUT_SECONDS = 60.0


class LoginThrottle:
    """Consecutive-failure counter with a timed lockout, keyed by client IP.

    Single-process state (the deployment is single-replica); a restart
    clears it, which is acceptable because the lockout is a speed bump on
    top of Argon2 verification, not the only barrier.
    """

    def __init__(self, *, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._failures: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}

    def is_locked(self, key: str) -> bool:
        with self._lock:
            until = self._locked_until.get(key)
            if until is None:
                return False
            if self._now() < until:
                return True
            # Lockout window elapsed: forget the episode entirely.
            self._locked_until.pop(key, None)
            self._failures.pop(key, None)
            return False

    def record_failure(self, key: str) -> None:
        with self._lock:
            if self._locked_until.get(key, 0.0) > self._now():
                return
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            if count >= MAX_FAILURES:
                self._locked_until[key] = self._now() + LOCKOUT_SECONDS

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)

    def reset(self, key: str | None = None) -> None:
        """Clear one key, or every key when *key* is None (tests/ops)."""
        with self._lock:
            if key is None:
                self._failures.clear()
                self._locked_until.clear()
            else:
                self._failures.pop(key, None)
                self._locked_until.pop(key, None)
