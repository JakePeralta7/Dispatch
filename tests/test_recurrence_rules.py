"""Pure recurrence-engine tests: RRULE subset, calendar math, timezone/DST.

No database and no skips: the engine is a pure module, so these run in every
environment (the DB-backed reminder/recurrence tests live in
``test_scheduler.py``).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.services.recurrence_rules import (
    OCCURRENCE_TIME,
    RecurrenceSpec,
    next_occurrence,
    next_occurrence_date,
    parse_rrule,
    render_rrule,
    spec_from_payload,
    validate_spec,
)


def _local(day: date, zone: str = "UTC") -> datetime:
    return datetime.combine(day, OCCURRENCE_TIME, tzinfo=ZoneInfo(zone))


def _next(spec: RecurrenceSpec, anchor: datetime, after: datetime) -> datetime:
    """The next occurrence, narrowed to datetime (these cases always recur)."""
    moment = next_occurrence(spec, anchor, after)
    assert moment is not None
    return moment


def _offset_seconds(moment: datetime) -> float:
    """The UTC offset in seconds; aware datetimes always carry one here."""
    offset = moment.utcoffset()
    assert offset is not None
    return offset.total_seconds()


# --- RRULE text boundary -------------------------------------------------------


def test_parse_and_render_roundtrip() -> None:
    spec = parse_rrule("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;UNTIL=20261231")
    assert spec == RecurrenceSpec(
        freq="weekly",
        interval=2,
        weekdays=(1, 3),
        until_date=date(2026, 12, 31),
    )
    assert render_rrule(spec) == "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;UNTIL=20261231"
    assert parse_rrule("RRULE:" + render_rrule(spec)) == spec


def test_parse_rejects_unsupported_parts_explicitly() -> None:
    with pytest.raises(ValueError, match="Unsupported RRULE parts: COUNT"):
        parse_rrule("FREQ=DAILY;COUNT=5")
    with pytest.raises(ValueError, match="plain weekday codes"):
        parse_rrule("FREQ=MONTHLY;BYDAY=1MO")
    with pytest.raises(ValueError, match="FREQ"):
        parse_rrule("INTERVAL=2")


def test_validate_rejects_mismatched_parts_and_bad_timezone() -> None:
    with pytest.raises(ValueError, match="weekdays are only valid for weekly"):
        validate_spec(RecurrenceSpec(freq="daily", weekdays=(1,)))
    with pytest.raises(ValueError, match="month_days are only valid for monthly"):
        validate_spec(RecurrenceSpec(freq="weekly", month_days=(1,)))
    with pytest.raises(ValueError, match="Unknown timezone"):
        validate_spec(RecurrenceSpec(freq="daily", timezone="Mars/Olympus"))
    with pytest.raises(ValueError, match="interval"):
        validate_spec(RecurrenceSpec(freq="daily", interval=0))


def test_payload_prefers_rrule_text_and_keeps_timezone() -> None:
    spec = spec_from_payload(
        {"rrule": "FREQ=DAILY;INTERVAL=3", "timezone": "Europe/Berlin", "interval": 9}
    )
    assert spec.freq == "daily" and spec.interval == 3
    assert spec.timezone == "Europe/Berlin"
    structured = spec_from_payload({"freq": "monthly", "month_days": [1, 15]})
    assert structured.month_days == (1, 15)


# --- calendar math -------------------------------------------------------------


def test_daily_interval_and_late_completion_skip_backlog() -> None:
    spec = RecurrenceSpec(freq="daily", interval=3)
    anchor = _local(date(2026, 1, 1))
    assert _next(spec, anchor, anchor).date() == date(2026, 1, 4)
    late = _local(date(2026, 3, 15))
    assert _next(spec, anchor, late).date() == date(2026, 3, 17)


def test_weekly_byday_and_interval() -> None:
    spec = RecurrenceSpec(freq="weekly", interval=2, weekdays=(1, 3))
    anchor = _local(date(2026, 1, 5))  # Monday
    assert _next(spec, anchor, anchor).date() == date(2026, 1, 7)
    after_wednesday = _local(date(2026, 1, 7))
    assert _next(spec, anchor, after_wednesday).date() == date(2026, 1, 19)


def test_monthly_31_skips_short_months() -> None:
    spec = RecurrenceSpec(freq="monthly", month_days=(31,))
    anchor = _local(date(2026, 1, 31))
    after = _local(date(2026, 1, 31))
    assert _next(spec, anchor, after).date() == date(2026, 3, 31)
    assert next_occurrence_date(spec, date(2026, 3, 31), _local(date(2026, 3, 31))) == date(
        2026, 5, 31
    )


def test_monthly_anchor_day_skips_invalid_months() -> None:
    spec = RecurrenceSpec(freq="monthly")
    anchor = _local(date(2026, 1, 31))
    assert _next(spec, anchor, anchor).date() == date(2026, 3, 31)


def test_yearly_feb_29_skips_non_leap_years() -> None:
    spec = RecurrenceSpec(freq="yearly")
    anchor = _local(date(2024, 2, 29))
    assert _next(spec, anchor, anchor).date() == date(2028, 2, 29)


def test_until_stops_generation() -> None:
    spec = RecurrenceSpec(freq="daily", until_date=date(2026, 1, 3))
    anchor = _local(date(2026, 1, 1))
    assert _next(spec, anchor, anchor).date() == date(2026, 1, 2)
    assert next_occurrence(spec, anchor, _local(date(2026, 1, 3))) is None


# --- timezone and DST ----------------------------------------------------------


def test_due_date_anchor_is_local_in_rule_timezone() -> None:
    spec = RecurrenceSpec(freq="daily", timezone="Pacific/Kiritimati")  # UTC+14
    anchor_day = date(2026, 6, 1)
    moment = _next(spec, _local(anchor_day, spec.timezone), _local(anchor_day, spec.timezone))
    assert moment.date() == date(2026, 6, 2)
    assert _offset_seconds(moment) == 14 * 3600


def test_weekly_recurrence_keeps_local_time_across_spring_forward() -> None:
    zone = "America/New_York"
    spec = RecurrenceSpec(freq="weekly", weekdays=(7,), timezone=zone)  # Sundays
    anchor = _local(date(2026, 3, 1), zone)  # EST, UTC-5
    assert _offset_seconds(anchor) == -5 * 3600
    moment = next_occurrence(spec, anchor, anchor)
    assert moment is not None
    assert moment.date() == date(2026, 3, 8)  # DST starts that day
    assert moment.hour == 9  # wall clock preserved
    assert _offset_seconds(moment) == -4 * 3600  # EDT
    assert moment.astimezone(UTC).hour == 13


def test_daily_recurrence_keeps_local_time_across_fall_back() -> None:
    zone = "America/New_York"
    spec = RecurrenceSpec(freq="daily", timezone=zone)
    anchor = _local(date(2026, 10, 31), zone)  # EDT, UTC-4
    moment = next_occurrence(spec, anchor, anchor)
    assert moment is not None
    assert moment.date() == date(2026, 11, 1)  # DST ends that day
    assert moment.hour == 9
    assert _offset_seconds(moment) == -5 * 3600  # EST
    assert moment.astimezone(UTC).hour == 14
