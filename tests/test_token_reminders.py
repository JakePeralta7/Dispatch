"""D9 token rotation reminders: pure computation, serializer surfacing,
and the new-row rotation basis (Task 22b, reminder-only).

DB-backed auth/rotation regressions live in test_api_tokens_export.py
(next to the existing token lifecycle tests whose fixtures they reuse).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from app.models import ApiToken, utcnow
from app.schemas.token_reminders import rotation_reminder
from app.schemas.tokens import ApiTokenRead, api_token_read

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _days_ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


def _days_ahead(days: float) -> datetime:
    return NOW + timedelta(days=days)


# -- pure reminder table (mirrors the gateway Task 22a matrix) ----------------


def test_young_token_without_expiry_is_not_due() -> None:
    reminder = rotation_reminder(_days_ago(10), None, NOW)
    assert reminder.age_days == 10
    assert reminder.days_until_expiry is None
    assert reminder.rotation_due is False
    assert reminder.reasons == ()


def test_age_91_days_is_due_age_exceeded() -> None:
    reminder = rotation_reminder(_days_ago(91), None, NOW)
    assert reminder.age_days == 91
    assert reminder.rotation_due is True
    assert reminder.reasons == ("age_exceeded",)


def test_age_exactly_90_days_is_due_and_89_is_not() -> None:
    assert rotation_reminder(_days_ago(90), None, NOW).rotation_due is True
    just_under = rotation_reminder(NOW - timedelta(days=89, hours=23), None, NOW)
    assert just_under.rotation_due is False


def test_old_token_without_expiry_is_due_with_null_days_until_expiry() -> None:
    reminder = rotation_reminder(_days_ago(365), None, NOW)
    assert reminder.rotation_due is True
    assert reminder.reasons == ("age_exceeded",)
    assert reminder.days_until_expiry is None


def test_expiry_within_30_days_is_due_expiring_soon() -> None:
    reminder = rotation_reminder(_days_ago(10), _days_ahead(10), NOW)
    assert reminder.days_until_expiry == 10
    assert reminder.rotation_due is True
    assert reminder.reasons == ("expiring_soon",)


def test_expiry_exactly_30_days_out_is_due_31_is_not() -> None:
    soon = rotation_reminder(_days_ago(10), _days_ahead(30), NOW)
    assert soon.rotation_due is True
    assert soon.reasons == ("expiring_soon",)
    later = rotation_reminder(_days_ago(10), _days_ahead(31), NOW)
    assert later.rotation_due is False
    assert later.reasons == ()


def test_expiry_90_days_out_is_not_due() -> None:
    reminder = rotation_reminder(_days_ago(10), _days_ahead(90), NOW)
    assert reminder.days_until_expiry == 90
    assert reminder.rotation_due is False
    assert reminder.reasons == ()


def test_expiry_exactly_now_and_past_report_expired() -> None:
    at_now = rotation_reminder(_days_ago(10), NOW, NOW)
    assert at_now.days_until_expiry == 0
    assert at_now.reasons == ("expired",)
    past = rotation_reminder(_days_ago(10), _days_ago(5), NOW)
    assert past.days_until_expiry == -5
    assert past.reasons == ("expired",)


def test_age_and_expiring_soon_combine_in_stable_order() -> None:
    reminder = rotation_reminder(_days_ago(120), _days_ahead(6), NOW)
    assert reminder.rotation_due is True
    assert reminder.reasons == ("age_exceeded", "expiring_soon")


def test_naive_datetimes_are_read_as_utc() -> None:
    naive_now = datetime(2026, 12, 15, 12, 0)
    old = rotation_reminder(naive_now - timedelta(days=100), None, NOW)
    assert old.rotation_due is True
    expiring = rotation_reminder(_days_ago(10), naive_now + timedelta(days=10), NOW)
    assert expiring.reasons == ("expiring_soon",)
    naive_clock = rotation_reminder(_days_ago(100), None, naive_now)
    assert naive_clock.rotation_due is True


def test_non_utc_aware_datetimes_compare_by_instant() -> None:
    plus_two = timezone(timedelta(hours=2))
    created = (NOW - timedelta(days=100)).astimezone(plus_two)
    reminder = rotation_reminder(created, None, NOW)
    assert reminder.age_days == 100
    assert reminder.rotation_due is True


def test_future_created_at_is_not_due() -> None:
    reminder = rotation_reminder(_days_ahead(1), None, NOW)
    assert reminder.age_days == -1
    assert reminder.rotation_due is False


# -- serializer surfacing ------------------------------------------------------


def _token(created_at: datetime, *, expires_at: datetime | None = None) -> ApiToken:
    return ApiToken(
        id=7,
        user_id=1,
        name="old-token",
        token_hash="a" * 64,
        scopes=["read"],
        created_at=created_at,
        updated_at=created_at,
        last_used_at=None,
        expires_at=expires_at,
        revoked_at=None,
    )


def test_api_token_read_surfaces_reminder_fields() -> None:
    out = api_token_read(_token(utcnow() - timedelta(days=120)))
    assert out.age_days == 120
    assert out.days_until_expiry is None
    assert out.rotation_due is True
    assert out.rotation_reasons == ["age_exceeded"]


def test_api_token_read_young_token_is_not_due() -> None:
    out = api_token_read(_token(utcnow() - timedelta(days=3)))
    assert out.age_days == 3
    assert out.days_until_expiry is None
    assert out.rotation_due is False
    assert out.rotation_reasons == []


def test_api_token_read_expiring_soon() -> None:
    expires = utcnow() + timedelta(days=10, hours=1)
    out = api_token_read(_token(utcnow() - timedelta(days=3), expires_at=expires))
    assert out.days_until_expiry == 10
    assert out.rotation_due is True
    assert out.rotation_reasons == ["expiring_soon"]


def test_api_token_read_defaults_keep_old_constructors_valid() -> None:
    now = utcnow()
    out = ApiTokenRead(
        id=1,
        name="legacy",
        scopes=["read"],
        created_at=now,
        updated_at=now,
        last_used_at=None,
        expires_at=None,
        revoked_at=None,
    )
    assert out.age_days == 0
    assert out.days_until_expiry is None
    assert out.rotation_due is False
    assert out.rotation_reasons == []


# -- rotation resets the basis: Dispatch rotation is a NEW row -----------------
# There is no in-place rotate endpoint; operators create a fresh token and
# revoke the old one. The new row's created_at is now, so its reminder
# clock starts at zero without any issued_at column.


def test_rotation_by_new_row_resets_reminder_basis() -> None:
    now = utcnow()
    old_row = _token(now - timedelta(days=365))
    before = api_token_read(old_row)
    assert before.age_days == 365
    assert before.rotation_due is True
    assert before.rotation_reasons == ["age_exceeded"]
    # Rotation = a new token row (new secret, fresh created_at); the old
    # row is separately revoked. Nothing about the basis is carried over.
    new_row = _token(now)
    after = api_token_read(new_row)
    assert after.age_days == 0
    assert after.rotation_due is False
    assert after.rotation_reasons == []
    assert after.days_until_expiry is None
