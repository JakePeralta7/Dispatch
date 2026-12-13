"""Single-use WebSocket tickets bridging cookie auth to the socket handshake.

Browsers cannot attach an Authorization header (or any custom header) to a
WebSocket handshake, and the session cookie is deliberately not honoured on
the socket itself. The sanctioned exception to "tokens never in URL" is
therefore a short-lived, single-use ticket minted by an authenticated HTTP
POST and presented once in the /api/v1/ws?ticket=... query string. Only
its sha256 is retained, for at most 60 seconds, in memory.

A ticket also binds the credential identity that minted it (the session
fingerprint -- sha256 of the session cookie value, i.e. the Session row
token_hash -- or the API token row id), so the realtime manager can
revalidate that exact credential on every publish and terminate the socket
when it dies (password reset/change revokes sessions; tokens can be revoked).

In-process only: the store lives in one replica memory, which matches the
single-replica deployment pinned in compose.yaml. A multi-replica setup
would move tickets behind the same mint/consume seam (e.g. Postgres or
Redis), not change the wire protocol.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass

#: Ticket lifetime in seconds (the expires_in returned to clients).
TICKET_TTL_SECONDS = 60


@dataclass(frozen=True, slots=True)
class TicketGrant:
    """A spent ticket: the user plus the credential that minted it.

    credential_kind is "session" (fingerprint = sha256 of the
    session cookie value), "token" (api_token_id set), or None
    for legacy/manual mints that bind no credential (liveness then relies
    on the user row alone, as before).
    """

    user_id: int
    credential_kind: str | None = None
    credential_fingerprint: str | None = None
    api_token_id: int | None = None


class TicketStore:
    """In-memory sha256(ticket) -> grant fields store.

    Consumption is a single synchronous pop with no await between the
    expiry check and the removal, so two concurrent connects presenting the
    same ticket cannot both succeed under asyncio cooperative scheduling.
    """

    def __init__(self, ttl_seconds: float = TICKET_TTL_SECONDS) -> None:
        self._ttl_seconds = ttl_seconds
        self._tickets: dict[str, tuple[int, float, str | None, str | None, int | None]] = {}

    def mint(
        self,
        user_id: int,
        *,
        credential_kind: str | None = None,
        credential_fingerprint: str | None = None,
        api_token_id: int | None = None,
    ) -> str:
        """Create a ticket for user_id bound to a credential; return it once."""
        self._sweep_expired()
        ticket = secrets.token_urlsafe(32)
        key = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
        self._tickets[key] = (
            user_id,
            time.monotonic() + self._ttl_seconds,
            credential_kind,
            credential_fingerprint,
            api_token_id,
        )
        return ticket

    def consume_grant(self, ticket: str) -> TicketGrant | None:
        """Atomically spend ticket, returning its grant or None."""
        if not ticket:
            return None
        key = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
        entry = self._tickets.pop(key, None)
        if entry is None:
            return None
        user_id, expires_at, credential_kind, credential_fingerprint, api_token_id = entry
        if expires_at <= time.monotonic():
            return None
        return TicketGrant(
            user_id=user_id,
            credential_kind=credential_kind,
            credential_fingerprint=credential_fingerprint,
            api_token_id=api_token_id,
        )

    def consume(self, ticket: str) -> int | None:
        """Atomically spend ticket, returning the bound user id or None."""
        grant = self.consume_grant(ticket)
        return grant.user_id if grant is not None else None

    def _sweep_expired(self) -> None:
        """Drop expired tickets opportunistically (on each mint)."""
        now = time.monotonic()
        expired = [key for key, (_, exp, *_rest) in self._tickets.items() if exp <= now]
        for key in expired:
            del self._tickets[key]
