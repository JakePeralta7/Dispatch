"""Shared API error constructors for the canonical problem envelope.

The constructors themselves live in ``app.errors`` (below the API layer,
so ``app.auth`` and ``app.services`` can use them without importing
``app.api``); that module also renders the ``application/problem+json``
envelope with its legacy ``message``/``fields`` aliases. This module
re-exports the constructors for the existing ``app.api.errors`` import path
used by the routers.
"""

from __future__ import annotations

from app.errors import conflict, forbidden, not_found, validation_error

__all__ = ["conflict", "forbidden", "not_found", "validation_error"]
