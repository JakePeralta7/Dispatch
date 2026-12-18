"""Pure first-admin setup-token lifecycle policy.

Owns minting, digesting, constant-time verification, the global attempt
budget and completion for the singleton setup token. Nothing here touches
a database, advisory lock, logger or HTTP layer: the database-backed
adapter in `app.auth.setup` maps this policy onto the `SetupState` row,
takes the lock, flushes and emits the single bootstrap log line, while
`app.api.setup` keeps the request/response mapping.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime
from typing import Protocol

MAX_SETUP_ATTEMPTS = 10
SETUP_TOKEN_BYTES = 32


class SetupTokenState(Protocol):
    """The mutable fields the policy needs from a setup-state row."""

    token_hash: str | None
    attempts: int
    completed_at: datetime | None


def mint_setup_token() -> str:
    """Return a fresh high-entropy URL-safe setup token."""
    return secrets.token_urlsafe(SETUP_TOKEN_BYTES)


def hash_setup_token(token: str) -> str:
    """Return the SHA-256 hex digest stored for a setup token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SetupTokenPolicy:
    """The setup-token state machine, parameterised by its attempt budget."""

    def __init__(self, max_attempts: int = MAX_SETUP_ATTEMPTS) -> None:
        self.max_attempts = max_attempts

    def should_mint(self, state: SetupTokenState, *, rotate: bool) -> bool:
        """Whether a new token should be minted for this state.

        `rotate` (startup) always mints, even past an exhausted budget.
        Otherwise a token is minted only when none is usable: the hash is
        cleared and the budget is not yet exhausted.
        """
        if rotate:
            return True
        return state.token_hash is None and state.attempts < self.max_attempts

    def mint(self, state: SetupTokenState) -> str:
        """Mint a token, store only its digest and reset the attempt count."""
        token = mint_setup_token()
        state.token_hash = hash_setup_token(token)
        state.attempts = 0
        return token

    def verify(self, state: SetupTokenState | None, presented: str) -> bool:
        """Constant-time check of a presented token against the stored hash."""
        if state is None or state.token_hash is None:
            return False
        return hmac.compare_digest(hash_setup_token(presented), state.token_hash)

    def record_failure(self, state: SetupTokenState) -> None:
        """Record one failed presentation against the global budget.

        At or above the budget the hash is cleared and the count is left
        untouched; otherwise the count increments and reaching the budget
        clears the hash.
        """
        if state.attempts >= self.max_attempts:
            state.token_hash = None
            return
        state.attempts += 1
        if state.attempts >= self.max_attempts:
            state.token_hash = None

    def complete(self, state: SetupTokenState, *, now: datetime) -> None:
        """Close the setup path: stamp completion and clear the token state."""
        state.completed_at = now
        state.token_hash = None
        state.attempts = 0
