"""API-token rotation reminders (decision D9, reminder-only).

Pure computation: no I/O, no settings, no database. Expiry stays optional
and nothing here ever blocks authentication -- a token flagged due still
works exactly as before; operators are only nudged to rotate it.

Dispatch API tokens carry a nullable expires_at (None = never
expires), so both reminder branches are live. The age basis is the
token row's created_at: Dispatch has no in-place token rotation --
rotating means creating a new token row and revoking the old one -- so
a fresh token's clock starts at zero by construction and no separate
issue timestamp is needed.

Placement: this module lives in app.schemas (below app.auth in
the import-linter layers contract) so the token serializer can use it
without a schemas->auth import. Validity stays in app.auth.tokens,
deliberately untouched by this reminder-only feature. The semantics
mirror the gateway's auth/key_reminders.py (Task 22a) exactly.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

ROTATION_AGE_THRESHOLD_DAYS = 90
EXPIRY_WARNING_WINDOW_DAYS = 30

REASON_AGE_EXCEEDED = "age_exceeded"
REASON_EXPIRING_SOON = "expiring_soon"
REASON_EXPIRED = "expired"


@dataclass(frozen=True)
class RotationReminder:
    """Rotation-reminder facts for one credential.

    age_days and days_until_expiry are floor-day counts (timedelta
    .days semantics): fractional remainders drop, and values go
    negative under clock skew or after expiry. days_until_expiry is
    None when the credential has no expiry.
    """

    age_days: int
    days_until_expiry: int | None
    rotation_due: bool
    reasons: tuple[str, ...]


def _aware(value: datetime) -> datetime:
    # Stored timestamptz values are timezone-aware; naive values (some
    # drivers and test doubles) are read as UTC.
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def rotation_reminder(
    created_at: datetime,
    expires_at: datetime | None,
    now: datetime,
) -> RotationReminder:
    """Compute the reminder for a credential issued at created_at.

    Due when the credential is at least ROTATION_AGE_THRESHOLD_DAYS
    old (age_exceeded), expires within the next
    EXPIRY_WARNING_WINDOW_DAYS days (expiring_soon), or is already
    past its expiry (expired; informational here -- validity remains
    the auth layer's call, unchanged by this module). Reasons are emitted
    in that stable order. Naive datetimes are read as UTC.
    """
    created = _aware(created_at)
    current = _aware(now)
    age = current - created
    reasons: list[str] = []
    if age >= timedelta(days=ROTATION_AGE_THRESHOLD_DAYS):
        reasons.append(REASON_AGE_EXCEEDED)
    days_until_expiry: int | None = None
    if expires_at is not None:
        remaining = _aware(expires_at) - current
        days_until_expiry = remaining.days
        if remaining <= timedelta(0):
            reasons.append(REASON_EXPIRED)
        elif remaining <= timedelta(days=EXPIRY_WARNING_WINDOW_DAYS):
            reasons.append(REASON_EXPIRING_SOON)
    return RotationReminder(
        age_days=age.days,
        days_until_expiry=days_until_expiry,
        rotation_due=bool(reasons),
        reasons=tuple(reasons),
    )
