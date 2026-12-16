"""UI-owned runtime settings and encrypted secret storage.

`app_settings` is a singleton document (id=1) holding non-secret runtime
settings as JSONB, a global monotonic `revision` for optimistic
concurrency, timestamps, and the nullable actor who last saved it. The
one-time legacy environment import marker lives on the same row.

`app_setting_secret` holds only Fernet ciphertext (never plaintext) keyed
by the runtime setting key. Secrets are write-only through the API and
fail closed when the bootstrap encryption key is missing.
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
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin


class AppSettings(TimestampMixin, Base):
    """Singleton runtime settings document with a monotonic revision."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    values: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    legacy_env_imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL")
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="id_singleton"),
        Index("ix_app_settings_updated_by_user_id", "updated_by_user_id"),
    )


class AppSettingSecret(TimestampMixin, Base):
    """Encrypted write-only runtime secret; only ciphertext is persisted."""

    __tablename__ = "app_setting_secret"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (CheckConstraint("length(ciphertext) > 0", name="ciphertext_nonempty"),)
