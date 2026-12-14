"""Shared API error constructors for the ``{code, message, fields}`` shape.

The constructors themselves live in ``app.errors`` (below the API layer,
so ``app.auth`` and ``app.services`` can use them without importing
``app.api``); this module re-exports them for the existing
``app.api.errors`` import path used by the routers.
"""

from __future__ import annotations

from app.errors import conflict, forbidden, not_found, validation_error

__all__ = ["conflict", "forbidden", "not_found", "validation_error"]
