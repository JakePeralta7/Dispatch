"""Single-use WebSocket tickets bridging cookie auth to the socket handshake.

Browsers cannot attach an ``Authorization`` header (or any custom header) to a
WebSocket handshake, and the session cookie is deliberately not honoured on
the socket itself. The sanctioned exception to "tokens never in URL" is
therefore a short-lived, single-use ticket minted by an authenticated HTTP
POST and presented once in the ``/api/v1/ws?ticket=...`` query string. Only
its sha256 is retained, for at most 60 seconds, in memory.

In-process only: the store lives in one replica's memory, which matches the
single-replica deployment pinned in ``compose.yaml``. A multi-replica setup
would move tickets behind the same mint/consume seam (e.g. Postgres or
Redis), not change the wire protocol.
"""

from __future__ import annotations

import hashlib
import secrets
import time

#: Ticket lifetime in seconds (the ``expires_in`` returned to clients).
TICKET_TTL_SECONDS = 60


class TicketStore:
    """In-memory ``sha256(ticket) -> (user_id, expires_at)`` store.

    Consumption is a single synchronous ``pop`` with no ``await`` between the
    expiry check and the removal, so two concurrent connects presenting the
    same ticket cannot both succeed under asyncio's cooperative scheduling.
    """

    def __init__(self, ttl_seconds: float = TICKET_TTL_SECONDS) -> None:
        self._ttl_seconds = ttl_seconds
        self._tickets: dict[str, tuple[int, float]] = {}

    def mint(self, user_id: int) -> str:
        """Create a ticket for *user_id* and return its plaintext once."""
        self._sweep_expired()
        ticket = secrets.token_urlsafe(32)
        key = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
        self._tickets[key] = (user_id, time.monotonic() + self._ttl_seconds)
        return ticket

    def consume(self, ticket: str) -> int | None:
        """Atomically spend *ticket*, returning the bound user id or ``None``."""
        if not ticket:
            return None
        key = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
        # Pop first, check second: no await anywhere in this method, so the
        # check-and-remove pair cannot interleave with another consume.
        entry = self._tickets.pop(key, None)
        if entry is None:
            return None
        user_id, expires_at = entry
        if expires_at <= time.monotonic():
            return None
        return user_id

    def _sweep_expired(self) -> None:
        """Drop expired tickets opportunistically (on each mint)."""
        now = time.monotonic()
        expired = [key for key, (_, exp) in self._tickets.items() if exp <= now]
        for key in expired:
            del self._tickets[key]
