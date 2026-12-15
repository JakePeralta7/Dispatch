"""Identity and access tables: users, sessions, setup state, API tokens, inbox."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin


class User(TimestampMixin, Base):
    """A person (or the CLI's target account) able to sign in.

    ``is_instance_admin`` is the instance-wide grant; workspace/project roles
    live on the membership tables. Users are disabled, never deleted.

    Password users carry an Argon2id ``password_hash``; single-sign-on users
    (provisioned by ``sub``, see app/auth/oidc.py) have ``password_hash``
    NULL and ``oidc_subject`` set. ``oidc_subject`` is unique where present
    (partial index below) so each issuer subject maps to exactly one user;
    password users leave it NULL and never collide.
    """

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    display_name: Mapped[str] = mapped_column(String(150), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    oidc_subject: Mapped[str | None] = mapped_column(String(255))
    is_instance_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    is_disabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("username", name="uq_user_username"),
        UniqueConstraint("email", name="uq_user_email"),
        Index(
            "uq_user_oidc_subject",
            "oidc_subject",
            unique=True,
            postgresql_where=text("oidc_subject IS NOT NULL"),
        ),
    )


class Session(TimestampMixin, Base):
    """A server-side login session; only the sha256 of the opaque id is stored."""

    __tablename__ = "session"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_session_token_hash"),
        Index("ix_session_user_id", "user_id"),
    )


class SetupState(TimestampMixin, Base):
    """Singleton row (id=1) holding the first-admin setup-token state.

    Only the SHA-256 hash of the single-use setup token is stored, never the
    plaintext. ``attempts`` counts consecutive failed bootstrap presentations
    under the global budget; reaching it clears ``token_hash``. Every app start
    while no instance admin exists rotates in a fresh token (resetting
    ``attempts``), so a restart re-mints regardless. A successful first-admin
    creation clears both fields and stamps ``completed_at`` (migration 0002),
    closing the setup path permanently; the ``id = 1`` check enforces the
    singleton in the database rather than by convention alone.
    """

    __tablename__ = "setup_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (CheckConstraint("id = 1", name="id_singleton"),)


class ApiToken(TimestampMixin, Base):
    """A ``dsp_`` bearer token; the plaintext is shown once, only sha256 is kept."""

    __tablename__ = "api_token"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_api_token_token_hash"),
        Index("ix_api_token_user_id", "user_id"),
    )


class SavedFilter(TimestampMixin, Base):
    """A named, per-user stored task-filter criteria set (replayed client-side).

    ``project_id`` is the optional scope (null = every project); ``criteria``
    carries the validated filter shape the list endpoints accept.
    """

    __tablename__ = "saved_filter"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    criteria: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (Index("ix_saved_filter_user_id", "user_id"),)


class InboxRead(TimestampMixin, Base):
    """Read state for the derived inbox (one row per user/activity pair)."""

    __tablename__ = "inbox_read"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    activity_id: Mapped[int] = mapped_column(
        ForeignKey("activity_event.id", ondelete="CASCADE"), primary_key=True
    )

    __table_args__ = (Index("ix_inbox_read_activity_id", "activity_id"),)
