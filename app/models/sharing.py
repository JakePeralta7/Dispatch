"""External sharing: public read-only capability links (E19).

A ShareLink is a bearer capability for one target -- a project, one of its
boards, or one task -- created by a project admin. Only the SHA-256 of the
token is stored (the plaintext is returned exactly once at creation), an
optional password is stored as an Argon2 hash, and expiry/revocation are
explicit columns. The public reader resolves the token to exactly that single
target and never exposes another project, comments, attachments or people's
account fields.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check

#: What a link exposes: the whole project, one board, or one task.
SHARE_SCOPES = ("project", "board", "task")


class ShareLink(TimestampMixin, Base):
    """One public read-only share link, scoped to a single target.

    ``project_id`` is always set (the owning project); ``board_id``/``task_id``
    narrow the scope and are enforced by the CHECK constraint so a row can
    never point at two targets or at a board/task without its project.
    ``token_hash`` is the SHA-256 hex of the plaintext capability; the
    plaintext is never persisted. ``password_hash`` is an Argon2id hash of the
    optional link password (never the password itself). ``last_used_at`` is
    coalesced metadata, not an audit source.
    """

    __tablename__ = "share_link"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    board_id: Mapped[int | None] = mapped_column(ForeignKey("board.id", ondelete="CASCADE"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"))
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    label: Mapped[str | None] = mapped_column(String(150))
    #: SHA-256 hex of the capability token; unique so lookup is one index probe.
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    #: First characters of the live token for display (never enough to use it).
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    access_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    __table_args__ = (
        CheckConstraint(enum_check("scope", SHARE_SCOPES), name="scope"),
        CheckConstraint(
            "(scope = 'project' AND board_id IS NULL AND task_id IS NULL) OR "
            "(scope = 'board' AND board_id IS NOT NULL AND task_id IS NULL) OR "
            "(scope = 'task' AND task_id IS NOT NULL AND board_id IS NULL)",
            name="target_matches_scope",
        ),
        CheckConstraint("access_count >= 0", name="access_count_non_negative"),
        UniqueConstraint("token_hash", name="uq_share_link_token_hash"),
        Index("ix_share_link_project_id", "project_id"),
        Index("ix_share_link_expires_at", "expires_at"),
    )


__all__ = ["SHARE_SCOPES", "ShareLink"]
