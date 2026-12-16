"""Database repository for the runtime settings document and secrets.

All writes go through the singleton `app_settings` row. The optimistic
update is a single conditional `UPDATE ... WHERE revision = :expected`
so concurrent saves cannot silently overwrite each other; the loser sees
no returned row and the service answers 409. Secret ciphertext rows are
mutated in the same transaction as the revision bump.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AppSettings, AppSettingSecret, utcnow

SETTINGS_ROW_ID = 1


async def get_settings_row(db: AsyncSession, *, for_update: bool = False) -> AppSettings | None:
    stmt = (
        select(AppSettings)
        .where(AppSettings.id == SETTINGS_ROW_ID)
        .execution_options(populate_existing=True)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def ensure_settings_row(db: AsyncSession) -> None:
    """Insert the singleton at revision 0 when absent (truncated test DBs)."""
    stmt = (
        pg_insert(AppSettings)
        .values(id=SETTINGS_ROW_ID, revision=0, values={})
        .on_conflict_do_nothing(index_elements=["id"])
    )
    await db.execute(stmt)


async def optimistic_update(
    db: AsyncSession,
    *,
    expected_revision: int,
    values: dict[str, Any],
    actor_user_id: int | None,
) -> int | None:
    """Bump revision and replace values iff the current revision matches."""
    stmt = (
        update(AppSettings)
        .where(
            AppSettings.id == SETTINGS_ROW_ID,
            AppSettings.revision == expected_revision,
        )
        .values(
            revision=AppSettings.revision + 1,
            values=values,
            updated_at=utcnow(),
            updated_by_user_id=actor_user_id,
        )
        .returning(AppSettings.revision)
        .execution_options(synchronize_session=False)
    )
    row = (await db.execute(stmt)).first()
    return int(row[0]) if row is not None else None


async def list_secret_rows(db: AsyncSession) -> dict[str, str]:
    rows = (
        await db.scalars(
            select(AppSettingSecret)
            .order_by(AppSettingSecret.key)
            .execution_options(populate_existing=True)
        )
    ).all()
    return {row.key: row.ciphertext for row in rows}


async def get_secret_row(db: AsyncSession, key: str) -> AppSettingSecret | None:
    stmt = (
        select(AppSettingSecret)
        .where(AppSettingSecret.key == key)
        .execution_options(populate_existing=True)
    )
    return await db.scalar(stmt)


async def upsert_secret(
    db: AsyncSession,
    *,
    key: str,
    ciphertext: str,
    actor_user_id: int | None = None,
) -> None:
    now = utcnow()
    stmt = (
        pg_insert(AppSettingSecret)
        .values(
            key=key,
            ciphertext=ciphertext,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=["key"],
            set_={"ciphertext": ciphertext, "updated_at": now},
        )
    )
    await db.execute(stmt)


async def delete_secret(db: AsyncSession, key: str) -> None:
    await db.execute(delete(AppSettingSecret).where(AppSettingSecret.key == key))
