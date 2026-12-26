"""Instance-admin security audit API: query, filter, paginate and export.

The audit table is separate from the business activity feed; this router is
under ``/admin`` so API tokens are refused by the existing prefix rules and
only an instance-admin session can read it. Exports are bounded by the
``security_export_max_rows`` runtime setting and carry only already-redacted
rows (no secrets, tokens or codes are ever stored).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import Select, select

from app.api.deps import DbSession, InstanceAdminCaller
from app.csv_export import csv_response, render_csv_rows
from app.models import SecurityEvent
from app.request_state import settings_from_request
from app.schemas.security import SecurityEventPage, SecurityEventRead

router = APIRouter(tags=["security-audit"])

Outcome = Literal["success", "failure", "denied", "info"]

_EXPORT_COLUMNS = (
    "id",
    "created_at",
    "event_type",
    "outcome",
    "user_id",
    "actor_id",
    "ip_address",
    "request_id",
    "detail",
)


def _as_utc(value: datetime | None) -> datetime | None:
    """Treat a naive query timestamp as UTC (the columns are timestamptz)."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _filtered(
    *,
    event_type: str | None,
    outcome: str | None,
    user_id: int | None,
    actor_id: int | None,
    since: datetime | None,
    until: datetime | None,
) -> Select[SecurityEvent]:
    since = _as_utc(since)
    until = _as_utc(until)
    stmt = select(SecurityEvent)
    if event_type:
        stmt = stmt.where(SecurityEvent.event_type == event_type)
    if outcome:
        stmt = stmt.where(SecurityEvent.outcome == outcome)
    if user_id is not None:
        stmt = stmt.where(SecurityEvent.user_id == user_id)
    if actor_id is not None:
        stmt = stmt.where(SecurityEvent.actor_id == actor_id)
    if since is not None:
        stmt = stmt.where(SecurityEvent.created_at >= since)
    if until is not None:
        stmt = stmt.where(SecurityEvent.created_at <= until)
    return stmt


def _read(row: SecurityEvent) -> SecurityEventRead:
    return SecurityEventRead(
        id=row.id,
        created_at=row.created_at,
        event_type=row.event_type,
        outcome=row.outcome,
        user_id=row.user_id,
        actor_id=row.actor_id,
        ip_address=row.ip_address,
        user_agent=row.user_agent,
        request_id=row.request_id,
        detail=dict(row.detail or {}),
    )


@router.get("/admin/security-events", response_model=SecurityEventPage)
async def list_security_events(
    current: InstanceAdminCaller,
    db: DbSession,
    event_type: str | None = Query(default=None, max_length=64),
    outcome: Outcome | None = None,
    user_id: int | None = None,
    actor_id: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> SecurityEventPage:
    """Newest-first page of audit events with an id cursor."""
    stmt = _filtered(
        event_type=event_type,
        outcome=outcome,
        user_id=user_id,
        actor_id=actor_id,
        since=since,
        until=until,
    )
    if before_id is not None:
        stmt = stmt.where(SecurityEvent.id < before_id)
    rows = list((await db.scalars(stmt.order_by(SecurityEvent.id.desc()).limit(limit + 1))).all())
    has_more = len(rows) > limit
    page = rows[:limit]
    return SecurityEventPage(
        items=[_read(row) for row in page],
        next_before_id=page[-1].id if has_more and page else None,
    )


@router.get("/admin/security-events/export")
async def export_security_events(
    request: Request,
    current: InstanceAdminCaller,
    db: DbSession,
    format: Literal["csv", "ndjson"] = "csv",
    event_type: str | None = Query(default=None, max_length=64),
    outcome: Outcome | None = None,
    user_id: int | None = None,
    actor_id: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> Response:
    """Bounded CSV/NDJSON export of the filtered audit log (admin only)."""
    cap = settings_from_request(request).security_export_max_rows
    stmt = _filtered(
        event_type=event_type,
        outcome=outcome,
        user_id=user_id,
        actor_id=actor_id,
        since=since,
        until=until,
    )
    # Take the NEWEST cap rows (a capped export must not silently lose the
    # most recent events), then render them oldest-first.
    rows = list((await db.scalars(stmt.order_by(SecurityEvent.id.desc()).limit(cap))).all())
    rows.reverse()
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    if format == "ndjson":
        lines = [
            json.dumps(
                {
                    "id": row.id,
                    "created_at": row.created_at.isoformat(),
                    "event_type": row.event_type,
                    "outcome": row.outcome,
                    "user_id": row.user_id,
                    "actor_id": row.actor_id,
                    "ip_address": row.ip_address,
                    "user_agent": row.user_agent,
                    "request_id": row.request_id,
                    "detail": row.detail or {},
                },
                separators=(",", ":"),
            )
            for row in rows
        ]
        body = "\n".join(lines) + ("\n" if lines else "")
        return Response(
            content=body,
            media_type="application/x-ndjson",
            headers={
                "Content-Disposition": f'attachment; filename="security-events-{stamp}.ndjson"'
            },
        )
    csv_rows: list[list[object]] = [list(_EXPORT_COLUMNS)]
    for row in rows:
        csv_rows.append(
            [
                row.id,
                row.created_at.isoformat(),
                row.event_type,
                row.outcome,
                "" if row.user_id is None else row.user_id,
                "" if row.actor_id is None else row.actor_id,
                row.ip_address,
                row.request_id,
                json.dumps(row.detail or {}, sort_keys=True, separators=(",", ":")),
            ]
        )
    body = render_csv_rows(csv_rows, lineterminator="\r\n")
    return csv_response(body, f"security-events-{stamp}.csv", Response)
