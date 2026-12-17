"""Idempotency ledger for replayable API mutations.

One row per ``(scope_hash, key_hash)`` stores the first outcome of a
mutating request so a retry with the same ``Idempotency-Key`` replays it
instead of repeating the side effects. Nothing here is a secret: the key
itself is never stored, only its SHA-256, and ``scope_hash`` covers the
project, caller, endpoint and key so unrelated callers can never collide.

``task_id`` is a plain integer with deliberately no foreign key: deleting
the task must not delete the ledger row and resurrect a duplicate on
replay. Rows expire after the documented TTL and are purged by the
retention sweep (``app.retention``).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import utcnow


class TaskIdempotency(Base):
    """A stored task-creation outcome keyed by hashed scope + key.

    ``response_status``/``response_body`` hold the replayable HTTP outcome;
    a row claimed but not yet completed carries ``response_status`` 0 (no
    real HTTP status) until the creating transaction commits.
    """

    __tablename__ = "task_idempotency"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    task_id: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("scope_hash", "key_hash", name="uq_task_idempotency_scope_key"),
    )
