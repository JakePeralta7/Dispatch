"""Pure recurrence-rule engine (documented RFC 5545 subset).

Recurrence is computed in the rule's IANA timezone on local wall-clock
dates anchored at 09:00 local time. Because the anchor time is a fixed
local time, a daily/weekly rule crossing a DST boundary keeps the same
local clock time while its UTC instant shifts by the offset change -- the
property the timezone/DST tests pin. Monthly rules skip months without the
requested day (31st -> February is skipped), matching RRULE BYMONTHDAY.

Supported RRULE parts: FREQ (DAILY/WEEKLY/MONTHLY/YEARLY), INTERVAL,
BYDAY (plain weekdays, weekly only), BYMONTHDAY (monthly only) and UNTIL.
COUNT and ordinal BYDAY (``1MO``) are rejected explicitly rather than
silently misread. The structured :class:`RecurrenceSpec` is the canonical
form; :func:`parse_rrule` / :func:`render_rrule` are the text boundary.

No database or app imports beyond the vocabulary tuple: unit-testable in
isolation.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.vocabularies import RECURRENCE_FREQUENCIES

#: Local wall-clock time every computed occurrence lands on.
OCCURRENCE_TIME = time(9, 0)

#: Upper bound on calendar steps while searching for the next occurrence.
_MAX_STEPS = 10_000

_WEEKDAY_CODES = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


@dataclass(frozen=True, slots=True)
class RecurrenceSpec:
    """Validated recurrence rule in its canonical structured form."""

    freq: str
    interval: int = 1
    weekdays: tuple[int, ...] = ()
    month_days: tuple[int, ...] = ()
    until_date: date | None = None
    timezone: str = "UTC"

    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        raise ValueError(
            f"Unknown timezone {name!r}; use an IANA name like Europe/Berlin."
        ) from None


def validate_spec(spec: RecurrenceSpec) -> RecurrenceSpec:
    """Return *spec* normalised, or raise ValueError with a field message."""
    if spec.freq not in RECURRENCE_FREQUENCIES:
        raise ValueError(f"freq must be one of: {', '.join(RECURRENCE_FREQUENCIES)}")
    if not 1 <= spec.interval <= 365:
        raise ValueError("interval must be between 1 and 365")
    _zone(spec.timezone)
    weekdays = tuple(sorted(set(spec.weekdays)))
    if weekdays and spec.freq != "weekly":
        raise ValueError("weekdays are only valid for weekly recurrence")
    if any(day < 1 or day > 7 for day in weekdays):
        raise ValueError("weekdays use ISO numbers 1 (Monday) through 7 (Sunday)")
    month_days = tuple(sorted(set(spec.month_days)))
    if month_days and spec.freq != "monthly":
        raise ValueError("month_days are only valid for monthly recurrence")
    if any(day < 1 or day > 31 for day in month_days):
        raise ValueError("month_days must be between 1 and 31")
    return replace(spec, weekdays=weekdays, month_days=month_days)


def _weekday_index(day: date) -> int:
    """ISO weekday (1=Monday .. 7=Sunday)."""
    return day.isoweekday()


def _local(zone: ZoneInfo, day: date) -> datetime:
    return datetime.combine(day, OCCURRENCE_TIME, tzinfo=zone)


def _candidates_for(spec: RecurrenceSpec, anchor: date, after_date: date) -> list[date] | None:
    """Ordered candidate-date window at/after *after_date*, or None."""
    if spec.freq == "daily":
        delta = max(0, (after_date - anchor).days)
        steps = delta // spec.interval
        first = anchor + timedelta(days=steps * spec.interval)
        if first < after_date:
            first += timedelta(days=spec.interval)
        return [first + timedelta(days=index * spec.interval) for index in range(8)]

    if spec.freq == "weekly":
        days = spec.weekdays or (_weekday_index(anchor),)
        anchor_week = anchor - timedelta(days=anchor.weekday())
        after_week = after_date - timedelta(days=after_date.weekday())
        weeks = max(0, (after_week - anchor_week).days // 7)
        weeks -= weeks % spec.interval
        result: list[date] = []
        for step in range(8):
            week_start = anchor_week + timedelta(weeks=(weeks + step * spec.interval))
            for weekday in days:
                result.append(week_start + timedelta(days=weekday - 1))
        return sorted(set(result))

    if spec.freq in {"monthly", "yearly"}:
        months = spec.interval if spec.freq == "monthly" else spec.interval * 12
        anchor_index = anchor.year * 12 + anchor.month - 1
        after_index = after_date.year * 12 + after_date.month - 1
        steps = max(0, (after_index - anchor_index) // months)
        if anchor_index + steps * months < after_index:
            steps += 1
        result = []
        for step in range(24):
            index = anchor_index + (steps + step) * months
            year, month0 = divmod(index, 12)
            month = month0 + 1
            days = spec.month_days or (anchor.day,)
            if spec.freq == "yearly" and not spec.month_days and month != anchor.month:
                continue
            for day in days:
                try:
                    result.append(date(year, month, day))
                except ValueError:
                    continue
        return result
    return None


def next_occurrence(spec: RecurrenceSpec, anchor: datetime, after: datetime) -> datetime | None:
    """First occurrence strictly after *after*, or None past UNTIL.

    *anchor* is the series' original due instant; *after* is normally the
    later of the source due instant and "now", so a late completion skips
    occurrences that already passed instead of backfilling them.
    """
    spec = validate_spec(spec)
    zone = spec.zone()
    anchor_local = anchor.astimezone(zone)
    after_local = after.astimezone(zone)
    candidates = _candidates_for(spec, anchor_local.date(), after_local.date())
    if candidates is None:  # pragma: no cover - validate_spec rejects others
        return None
    for day in candidates[:_MAX_STEPS]:
        moment = _local(zone, day)
        if moment <= after_local:
            continue
        if spec.until_date is not None and day > spec.until_date:
            return None
        return moment
    return None


def next_occurrence_date(spec: RecurrenceSpec, anchor: date, after: datetime) -> date | None:
    """Next occurrence's local date, anchored on *anchor* at 09:00 local."""
    zone = spec.zone()
    moment = next_occurrence(spec, _local(zone, anchor), after)
    return None if moment is None else moment.date()


def _parse_until(raw: str) -> date:
    value = raw.strip()
    if len(value) == 8 and value.isdigit():
        try:
            return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))
        except ValueError:
            raise ValueError("UNTIL must be a valid date (YYYYMMDD or ISO).") from None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        raise ValueError("UNTIL must be YYYYMMDD or an ISO date.") from None


def parse_rrule(text: str) -> RecurrenceSpec:
    """Parse the supported RRULE subset into a validated spec."""
    raw = text.strip()
    if raw.upper().startswith("RRULE:"):
        raw = raw[6:]
    if not raw:
        raise ValueError("rrule must not be empty")
    parts: dict[str, str] = {}
    for chunk in raw.split(";"):
        if not chunk.strip():
            continue
        key, sep, value = chunk.partition("=")
        if not sep or not key.strip() or not value.strip():
            raise ValueError(f"Malformed RRULE part {chunk!r}.")
        parts[key.strip().upper()] = value.strip().upper()

    unsupported = set(parts) - {"FREQ", "INTERVAL", "BYDAY", "BYMONTHDAY", "UNTIL"}
    if unsupported:
        raise ValueError(
            "Unsupported RRULE parts: "
            + ", ".join(sorted(unsupported))
            + " (supported: FREQ, INTERVAL, BYDAY, BYMONTHDAY, UNTIL)."
        )
    freq = parts.get("FREQ")
    if freq is None:
        raise ValueError("RRULE requires FREQ.")
    if freq not in {value.upper() for value in RECURRENCE_FREQUENCIES}:
        raise ValueError("FREQ must be DAILY, WEEKLY, MONTHLY or YEARLY.")
    interval = 1
    if "INTERVAL" in parts:
        try:
            interval = int(parts["INTERVAL"])
        except ValueError:
            raise ValueError("INTERVAL must be an integer.") from None
    weekdays: tuple[int, ...] = ()
    if "BYDAY" in parts:
        days: list[int] = []
        for code in parts["BYDAY"].split(","):
            if code not in _WEEKDAY_CODES:
                raise ValueError(
                    f"BYDAY supports plain weekday codes only (MO,TU,WE,TH,FR,SA,SU); got {code!r}."
                )
            days.append(_WEEKDAY_CODES.index(code) + 1)
        weekdays = tuple(days)
    month_days: tuple[int, ...] = ()
    if "BYMONTHDAY" in parts:
        try:
            month_days = tuple(int(value) for value in parts["BYMONTHDAY"].split(","))
        except ValueError:
            raise ValueError("BYMONTHDAY must be comma-separated integers.") from None
    until = _parse_until(parts["UNTIL"]) if "UNTIL" in parts else None
    return validate_spec(
        RecurrenceSpec(
            freq=freq.lower(),
            interval=interval,
            weekdays=weekdays,
            month_days=month_days,
            until_date=until,
        )
    )


def render_rrule(spec: RecurrenceSpec) -> str:
    """Canonical RRULE text for display (inverse of :func:`parse_rrule`)."""
    parts = [f"FREQ={spec.freq.upper()}"]
    if spec.interval != 1:
        parts.append(f"INTERVAL={spec.interval}")
    if spec.weekdays:
        parts.append("BYDAY=" + ",".join(_WEEKDAY_CODES[day - 1] for day in spec.weekdays))
    if spec.month_days:
        parts.append("BYMONTHDAY=" + ",".join(str(day) for day in spec.month_days))
    if spec.until_date is not None:
        parts.append("UNTIL=" + spec.until_date.strftime("%Y%m%d"))
    return ";".join(parts)


def spec_from_payload(payload: Any) -> RecurrenceSpec:
    """Build a spec from an API payload (rrule text wins over loose parts)."""
    if not isinstance(payload, dict):
        raise ValueError("recurrence must be an object")
    rrule = payload.get("rrule")
    if isinstance(rrule, str) and rrule.strip():
        parsed = parse_rrule(rrule)
        if payload.get("timezone"):
            parsed = replace(parsed, timezone=str(payload["timezone"]))
        return validate_spec(parsed)
    freq = str(payload.get("freq") or "").lower()
    weekdays = tuple(int(day) for day in payload.get("weekdays") or ())
    month_days = tuple(int(day) for day in payload.get("month_days") or ())
    until_raw = payload.get("until_date")
    until = None if until_raw in (None, "") else date.fromisoformat(str(until_raw))
    return validate_spec(
        RecurrenceSpec(
            freq=freq,
            interval=int(payload.get("interval") or 1),
            weekdays=weekdays,
            month_days=month_days,
            until_date=until,
            timezone=str(payload.get("timezone") or "UTC"),
        )
    )
