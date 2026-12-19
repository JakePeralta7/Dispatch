"""First-admin setup-token lifecycle policy (re-exported from quoin_auth).

The shared package owns minting, digesting, constant-time verification, the
global attempt budget and completion. This module keeps Dispatch's import
surface for the database-backed adapter in `app.auth.setup` and its tests;
nothing here touches a database, advisory lock, logger or HTTP layer.
"""

from __future__ import annotations

from quoin_auth.setup_token import (
    MAX_SETUP_ATTEMPTS,
    SETUP_TOKEN_BYTES,
    SetupTokenPolicy,
    SetupTokenState,
    hash_setup_token,
    mint_setup_token,
)

__all__ = [
    "MAX_SETUP_ATTEMPTS",
    "SETUP_TOKEN_BYTES",
    "SetupTokenPolicy",
    "SetupTokenState",
    "hash_setup_token",
    "mint_setup_token",
]
