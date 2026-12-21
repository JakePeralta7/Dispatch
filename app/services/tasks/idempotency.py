"""Idempotent task creation: the ``Idempotency-Key`` claim/replay ledger
defined next to the create path it guards.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict
from app.models import (
    Project,
    TaskIdempotency,
    User,
    utcnow,
)
from app.schemas.tasks import (
    TaskCreate,
    TaskRead,
)
from app.services.authz import (
    require_project_role,
)
from app.services.tasks.activity import publish_activity_row
from app.services.tasks.mutations import (
    _create_task_flush,
    create_task,
)
from app.services.tasks.reads import _build_read

# --- idempotent task creation -------------------------------------------------
# POST /projects/{id}/tasks accepts an optional Idempotency-Key. The key is
# scoped to (project, caller, endpoint, key) and only ever stored hashed; a
# retry with the same key and fingerprint replays the stored response instead
# of creating a second task or a second task.created activity. The claim row
# is inserted in the SAME transaction as the task, so a validation failure
# rolls the claim back and a corrected retry can succeed.

_IDEMPOTENCY_KEY_MAX_LENGTH = 255
_IDEMPOTENCY_TTL = timedelta(days=7)
#: No real HTTP status: a claimed row carries this until its creator commits.
_IDEMPOTENCY_IN_PROGRESS_STATUS = 0
#: Bound for waiting on the unique index while another transaction holds an
#: uncommitted claim for the same key. A concurrent duplicate must fail fast
#: with 409 idempotency_in_progress instead of blocking until the winner
#: commits and turning into a replay.
_IDEMPOTENCY_CLAIM_LOCK_TIMEOUT_MS = 100
_CREATE_TASK_ENDPOINT = "POST /api/v1/projects/{project_id}/tasks"
#: Exactly the creation-affecting TaskCreate fields, in fingerprint order.
_FINGERPRINT_FIELDS = (
    "title",
    "description_json",
    "status_id",
    "board_id",
    "parent_task_id",
    "priority",
    "assignee_id",
    "assignees",
    "due_date",
    "start_date",
    "estimate",
    "custom_fields",
    "custom_field_values",
    "after_task_id",
    "before_task_id",
)


@dataclass(frozen=True, slots=True)
class TaskCreateOutcome:
    """A create response: the body plus whether it was replayed."""

    task: TaskRead
    status_code: int
    replayed: bool


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _validate_idempotency_key(key: str) -> None:
    # Deliberately not a FastAPI Header constraint: the contract is 400
    # (idempotency_key_invalid), not the framework's 422.
    if not key.strip() or len(key) > _IDEMPOTENCY_KEY_MAX_LENGTH:
        raise AppError(
            "idempotency_key_invalid",
            f"Idempotency-Key must be a non-empty string of at most "
            f"{_IDEMPOTENCY_KEY_MAX_LENGTH} characters.",
            400,
        )


def _idempotency_scope_hash(project_id: int, user_id: int) -> str:
    """SHA-256 of the canonical (project, caller, endpoint) scope.

    The key hash is the second half of the unique pair, and the token id is
    deliberately absent: rotating a token for the same user still replays.
    """
    return _sha256_hex(
        json.dumps([project_id, user_id, _CREATE_TASK_ENDPOINT], separators=(",", ":"))
    )


def _idempotency_key_hash(key: str) -> str:
    return _sha256_hex(key)


def _task_create_fingerprint(payload: TaskCreate) -> str:
    """SHA-256 over canonical JSON of the creation-affecting fields.

    ``assignees[]`` is canonicalised as a sorted set before hashing: member order
    never changes the resolved assignment (the service sorts it), while the
    primary is already carried by ``assignee_id``. Omitting the field from this
    fingerprint would let a reused key with different assignees replay the
    wrong task instead of answering 422 idempotency_key_reused.

    When ``assignees`` is absent (None) the key is omitted from the canonical
    payload entirely. Pre-E17 rows were hashed without it, and adding
    ``"assignees": null`` would change every existing fingerprint, turning a
    legitimate retry into a 422 before the stored response can be replayed.
    An explicitly provided list (even an empty one) is still hashed.
    """
    data = payload.model_dump(mode="json", include=set(_FINGERPRINT_FIELDS))
    if data.get("assignees") is None:
        data.pop("assignees", None)
    else:
        data["assignees"] = sorted({int(user_id) for user_id in data["assignees"]})
    canonical = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return _sha256_hex(canonical)


def _task_read_from_stored(body: dict[str, object]) -> TaskRead:
    """Validate a stored create response, tolerating pre-E17 rows.

    Idempotency rows live for seven days, spanning a deploy. Rows written
    before ``assignees[]`` existed replay with the set derived from the legacy
    assignee summary (or empty) instead of raising a Pydantic error (500) and
    breaking the documented retry contract.
    """
    candidate = dict(body)
    if "assignees" not in candidate:
        assignee = candidate.get("assignee")
        candidate["assignees"] = (
            [{"user": assignee, "is_primary": True}] if isinstance(assignee, dict) else []
        )
    return TaskRead.model_validate(candidate)


def _is_lock_timeout_error(exc: DBAPIError) -> bool:
    """Whether ``exc`` is PostgreSQL lock_timeout (SQLSTATE 55P03)."""
    return getattr(getattr(exc, "orig", None), "sqlstate", None) == "55P03"


async def _claim_idempotency_row(
    db: AsyncSession,
    *,
    scope_hash: str,
    key_hash: str,
    fingerprint: str,
    now: datetime,
) -> int | None:
    """Insert the in-progress claim row; the winning id or None on conflict.

    A committed conflicting row still makes ``ON CONFLICT DO NOTHING`` return
    no id so the caller replays or reports key reuse. An *uncommitted* row from
    a concurrent transaction would otherwise make this statement wait on the
    unique index until that transaction commits; a short transaction-local
    ``lock_timeout`` turns that in-flight contention into 409
    ``idempotency_in_progress`` while keeping the rest of the transaction's
    setting untouched.
    """
    statement = (
        pg_insert(TaskIdempotency)
        .values(
            scope_hash=scope_hash,
            key_hash=key_hash,
            fingerprint=fingerprint,
            response_status=_IDEMPOTENCY_IN_PROGRESS_STATUS,
            response_body={},
            task_id=None,
            expires_at=now + _IDEMPOTENCY_TTL,
            created_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_task_idempotency_scope_key")
        .returning(TaskIdempotency.id)
    )
    previous_timeout = str(await db.scalar(text("SELECT current_setting('lock_timeout')")) or "0")
    try:
        async with db.begin_nested():
            await db.execute(
                text("SELECT set_config('lock_timeout', :timeout, true)"),
                {"timeout": f"{_IDEMPOTENCY_CLAIM_LOCK_TIMEOUT_MS}ms"},
            )
            claimed = await db.scalar(statement)
    except DBAPIError as exc:
        lock_timeout = _is_lock_timeout_error(exc)
        # The savepoint rolled back; restore the outer transaction's setting
        # before mapping the failure or re-raising the original error.
        await db.execute(
            text("SELECT set_config('lock_timeout', :timeout, true)"),
            {"timeout": previous_timeout},
        )
        if lock_timeout:
            raise _in_progress_error() from None
        raise
    await db.execute(
        text("SELECT set_config('lock_timeout', :timeout, true)"),
        {"timeout": previous_timeout},
    )
    return int(claimed) if claimed is not None else None


async def _read_idempotency_row(
    db: AsyncSession, *, scope_hash: str, key_hash: str
) -> TaskIdempotency | None:
    # populate_existing: a row read before a lock wait must refresh to the
    # state the conflicting transaction committed.
    return await db.scalar(
        select(TaskIdempotency)
        .where(
            TaskIdempotency.scope_hash == scope_hash,
            TaskIdempotency.key_hash == key_hash,
        )
        .execution_options(populate_existing=True)
    )


def _in_progress_error() -> AppError:
    return conflict(
        "idempotency_in_progress",
        "A request with this Idempotency-Key is still in progress; retry later.",
    )


async def _complete_idempotent_create(
    db: AsyncSession,
    user: User,
    project: Project,
    payload: TaskCreate,
    claimed_id: int,
) -> TaskCreateOutcome:
    """Create the task, store the response on the claim, commit once, publish."""
    task, activity_row = await _create_task_flush(db, user, project, payload)
    read = await _build_read(db, user, project, task)
    await db.execute(
        update(TaskIdempotency)
        .where(TaskIdempotency.id == claimed_id)
        .values(
            response_status=201,
            response_body=read.model_dump(mode="json"),
            task_id=task.id,
        )
    )
    await db.commit()
    await publish_activity_row(db, activity_row)
    return TaskCreateOutcome(task=read, status_code=201, replayed=False)


async def create_task_idempotent(
    db: AsyncSession,
    user: User,
    project_id: int,
    payload: TaskCreate,
    idempotency_key: str | None,
) -> TaskCreateOutcome:
    """Create a task, optionally replaying a stored ``Idempotency-Key`` outcome.

    Without a key this is exactly :func:`create_task`. With a key: validate
    syntax, authorize (member+), then claim the hashed scope/key row with an
    ``INSERT ... ON CONFLICT DO NOTHING`` in the same transaction as the task.
    A lost claim either replays the stored response (same fingerprint), is a
    422 reuse (different fingerprint), a 409 while still in flight, or treats
    an expired row as new.
    """
    if idempotency_key is None:
        created = await create_task(db, user, project_id, payload)
        return TaskCreateOutcome(task=created, status_code=201, replayed=False)

    _validate_idempotency_key(idempotency_key)
    project, _role = await require_project_role(db, user, project_id, "member")
    scope_hash = _idempotency_scope_hash(project.id, user.id)
    key_hash = _idempotency_key_hash(idempotency_key)
    fingerprint = _task_create_fingerprint(payload)

    claimed_id = await _claim_idempotency_row(
        db,
        scope_hash=scope_hash,
        key_hash=key_hash,
        fingerprint=fingerprint,
        now=utcnow(),
    )
    if claimed_id is None:
        row = await _read_idempotency_row(db, scope_hash=scope_hash, key_hash=key_hash)
        if row is not None and row.expires_at <= utcnow():
            # Expired: treat as a new request, discarding the stale row.
            await db.execute(delete(TaskIdempotency).where(TaskIdempotency.id == row.id))
            claimed_id = await _claim_idempotency_row(
                db,
                scope_hash=scope_hash,
                key_hash=key_hash,
                fingerprint=fingerprint,
                now=utcnow(),
            )
            row = (
                None
                if claimed_id is not None
                else await _read_idempotency_row(db, scope_hash=scope_hash, key_hash=key_hash)
            )
        if claimed_id is None:
            if row is None:
                # The conflicting row vanished (concurrent rollback or purge)
                # after our claim lost; the safe answer is a retryable 409.
                raise _in_progress_error()
            if row.fingerprint != fingerprint:
                raise AppError(
                    "idempotency_key_reused",
                    "This Idempotency-Key was already used with a different request.",
                    422,
                )
            if row.response_status == _IDEMPOTENCY_IN_PROGRESS_STATUS:
                raise _in_progress_error()
            return TaskCreateOutcome(
                task=_task_read_from_stored(row.response_body),
                status_code=row.response_status,
                replayed=True,
            )
    return await _complete_idempotent_create(db, user, project, payload, claimed_id)
