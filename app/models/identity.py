"""Identity and access tables: users, sessions, setup state, API tokens, inbox."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import SAVED_VIEW_LAYOUTS, SAVED_VIEW_SHARINGS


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
    #: When the second factor was satisfied (or NULL while a login waits for
    #: it). Sessions of users without MFA are stamped at creation, so the
    #: request path never needs an extra MFA lookup.
    mfa_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The post-grace restricted state: the session may only manage MFA.
    mfa_setup_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_session_token_hash"),
        Index("ix_session_user_id", "user_id"),
    )


class UserMfa(TimestampMixin, Base):
    """Per-user TOTP state; the secret is stored only as Fernet ciphertext.

    ``enabled_at`` NULL means enrollment is pending (or the row only carries
    the enforcement grace marker): ``secret_ciphertext`` is set once an
    enrollment was started, and ``last_used_step`` is the highest accepted
    TOTP time step, so a code can never be replayed inside its window.
    ``grace_started_at`` starts the ``mfa_grace_days`` countdown the first
    time a user signs in under an enforcement policy without MFA.
    """

    __tablename__ = "user_mfa"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    secret_ciphertext: Mapped[str | None] = mapped_column(Text)
    enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_step: Mapped[int | None] = mapped_column(BigInteger)
    grace_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MfaRecoveryCode(TimestampMixin, Base):
    """A single-use recovery code, stored only as a keyed SHA-256 hash.

    The HMAC key derives from the server-side settings key, so a database
    dump alone cannot brute-force the 40-bit code space.
    """

    __tablename__ = "mfa_recovery_code"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("user_id", "code_hash", name="uq_mfa_recovery_code_user_hash"),
        Index("ix_mfa_recovery_code_user_id", "user_id"),
    )


class SecurityEvent(TimestampMixin, Base):
    """Append-only security audit row, separate from the business activity log.

    ``user_id`` is the subject (who the event is about), ``actor_id`` who
    caused it (NULL for anonymous attempts such as a failed login).
    ``detail`` is redacted before insert (no passwords, tokens, codes or
    hashes) and exported only to instance admins.
    """

    __tablename__ = "security_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    detail: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    request_id: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint("outcome IN ('success', 'failure', 'denied', 'info')", name="outcome"),
        Index("ix_security_event_created_at", "created_at"),
        Index("ix_security_event_type_created", "event_type", "created_at"),
        Index("ix_security_event_user_created", "user_id", "created_at"),
        Index("ix_security_event_actor_created", "actor_id", "created_at"),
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
    """A named stored view: filters plus layout, sort, grouping and columns.

    ``project_id`` is the optional scope (null = every project);
    ``criteria`` carries the validated filter shape the list endpoints
    accept. ``layout`` selects list/board/calendar/timeline presentation; ``sort``
    and ``group_by`` reuse the list-query codecs, ``visible_columns`` is
    the list-view column allowlist (empty = the default set) and
    ``sharing`` is ``private`` (owner only) or ``project`` (every member
    of the scoped project can read it; the owner keeps write access and
    project admins may also edit it). ``version`` is the optimistic
    concurrency counter for PATCH.
    """

    __tablename__ = "saved_filter"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    criteria: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    layout: Mapped[str] = mapped_column(
        String(20), nullable=False, default="list", server_default="list"
    )
    sort: Mapped[str | None] = mapped_column(String(120))
    group_by: Mapped[str | None] = mapped_column(String(120))
    visible_columns: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    sharing: Mapped[str] = mapped_column(
        String(20), nullable=False, default="private", server_default="private"
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(enum_check("layout", SAVED_VIEW_LAYOUTS), name="layout"),
        CheckConstraint(enum_check("sharing", SAVED_VIEW_SHARINGS), name="sharing"),
        Index("ix_saved_filter_user_id", "user_id"),
        Index("ix_saved_filter_project_id", "project_id"),
    )


class SavedViewDefault(TimestampMixin, Base):
    """A user's default saved view for one project (one row per user/project).

    Kept separate from ``SavedFilter`` so any view a user can see -- their
    own or a project-shared one -- can be their default without editing the
    view's owner-owned row.
    """

    __tablename__ = "saved_view_default"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
    )
    view_id: Mapped[int] = mapped_column(
        ForeignKey("saved_filter.id", ondelete="CASCADE"), nullable=False
    )

    __table_args__ = (Index("ix_saved_view_default_view_id", "view_id"),)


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
