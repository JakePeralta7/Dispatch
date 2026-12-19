"""Dependency-free process defaults shared across app layers.

This module deliberately imports nothing: both the settings module
(:mod:`app.config`) and the database plumbing (:mod:`app.db`) read the
same values without dragging FastAPI, SQLAlchemy or settings imports
across layers.
"""

from __future__ import annotations

#: Local-development PostgreSQL DSN used when DATABASE_URL is unset.
#: Compose always assembles DATABASE_URL from the discrete DATABASE_*
#: variables; this is the single literal for bare local runs and tests.
DEFAULT_DATABASE_URL = "postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch"
