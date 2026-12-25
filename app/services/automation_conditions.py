"""Automation condition snapshot, value helpers and per-field matchers.

The registry in :mod:`app.services.automation_registry` binds one match
handler per condition field; this module owns the pure matching logic so the
matchers stay testable without a database or registry side effects.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime

from app.schemas.automations import AutomationCondition


def int_set(value: object) -> set[int]:
    """Best-effort integer set from an int, a list, or their string forms."""
    if value is None:
        return set()
    raw = value if isinstance(value, (list, tuple)) else [value]
    out: set[int] = set()
    for item in raw:
        # Tolerate the "1,2" / "1 2" forms a text input or MCP caller sends:
        # silently dropping them made list conditions match nothing.
        parts = str(item).replace(",", " ").split()
        for part in parts:
            try:
                out.add(int(part))
            except ValueError:
                continue
    return out


def str_set(value: object) -> set[str]:
    if value is None:
        return set()
    raw = value if isinstance(value, (list, tuple)) else [value]
    return {str(item) for item in raw}


def as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def display(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value)
    return str(value)


@dataclass(slots=True)
class TaskSnapshot:
    """The fields a condition can read, from a live task or a dry-run sample."""

    title: str = ""
    description: str = ""
    status_id: int | None = None
    status_name: str | None = None
    category: str | None = None
    priority: str = "none"
    assignee_ids: list[int] = dataclass_field(default_factory=list)
    tag_ids: list[int] = dataclass_field(default_factory=list)
    custom_fields: dict[str, object] = dataclass_field(default_factory=dict)
    due_date: date | None = None
    start_date: date | None = None


def _match_id(actual: set[int], op: str, expected: set[int]) -> bool:
    if op == "is_empty":
        return not actual
    if op == "is_not_empty":
        return bool(actual)
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        return bool(actual & expected)
    if op == "not_in":
        return not (actual & expected)
    return False


def _match_scalar(actual: str | None, op: str, expected: object) -> bool:
    values = str_set(expected)
    if op == "is_empty":
        return not actual
    if op == "is_not_empty":
        return bool(actual)
    if op == "eq":
        return actual is not None and actual in values
    if op == "ne":
        return actual is None or actual not in values
    if op == "in":
        return actual is not None and actual in values
    if op == "not_in":
        return actual is None or actual not in values
    if op == "contains":
        return str(expected).casefold() in (actual or "").casefold()
    if op == "not_contains":
        return str(expected).casefold() not in (actual or "").casefold()
    return False


def _match_text(actual: str, op: str, expected: object) -> bool:
    text = (actual or "").casefold()
    needle = str(expected).casefold() if expected is not None else ""
    if op == "is_empty":
        return not text
    if op == "is_not_empty":
        return bool(text)
    if op == "eq":
        return text == needle
    if op == "ne":
        return text != needle
    if op == "contains":
        return needle in text
    if op == "not_contains":
        return needle not in text
    return False


def _match_date(actual: date | None, op: str, expected: object, today: date) -> bool:
    if op == "is_empty":
        return actual is None
    if op == "is_not_empty":
        return actual is not None
    if actual is None:
        return False
    if op == "within_days":
        try:
            window = int(str(expected))
        except TypeError, ValueError:
            return False
        return 0 <= (actual - today).days <= window
    target = as_date(expected)
    if target is None:
        return False
    if op == "eq":
        return actual == target
    if op == "before":
        return actual < target
    if op == "after":
        return actual > target
    return False


def match_status(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    actual: object = snapshot.status_id
    return (
        _match_id(int_set(actual), cond.op, int_set(cond.value)),
        display(actual),
    )


def match_category(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    return (
        _match_scalar(snapshot.category, cond.op, cond.value),
        display(snapshot.category),
    )


def match_assignee(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    primary = snapshot.assignee_ids[0] if snapshot.assignee_ids else None
    return (
        _match_id(int_set(primary), cond.op, int_set(cond.value)),
        display(primary),
    )


def match_co_assignee(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    rest = snapshot.assignee_ids[1:]
    return (
        _match_id(set(rest), cond.op, int_set(cond.value)),
        display(rest),
    )


def match_priority(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    return (
        _match_scalar(snapshot.priority, cond.op, cond.value),
        display(snapshot.priority),
    )


def match_tags(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    actual_tags = set(snapshot.tag_ids)
    expected_tags = int_set(cond.value)
    if cond.op == "is_empty":
        matched = not actual_tags
    elif cond.op == "is_not_empty":
        matched = bool(actual_tags)
    elif cond.op == "contains":
        matched = bool(actual_tags & expected_tags)
    elif cond.op == "not_contains":
        matched = not (actual_tags & expected_tags)
    else:
        matched = False
    return matched, display(sorted(actual_tags))


def match_custom_field(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    op = cond.op
    value = cond.value
    actual_value = snapshot.custom_fields.get(cond.key or "")
    if op in ("is_empty", "is_not_empty"):
        empty = actual_value in (None, "", [], {})
        return (empty if op == "is_empty" else not empty), display(actual_value)
    if op in ("before", "after"):
        actual_date = as_date(actual_value)
        return (
            _match_date(actual_date, op, value, today),
            display(actual_value),
        )
    if isinstance(actual_value, (int, float)) or isinstance(value, (int, float)):
        try:
            matched = float(str(actual_value)) == float(str(value))
            if op == "ne":
                matched = not matched
            if op == "in":
                matched = float(str(actual_value)) in {float(str(item)) for item in str_set(value)}
            return matched, display(actual_value)
        except TypeError, ValueError:
            pass
    if isinstance(actual_value, list):
        return (
            bool(set(map(str, actual_value)) & str_set(value)),
            display(actual_value),
        )
    return (
        _match_scalar(None if actual_value is None else str(actual_value), op, value),
        display(actual_value),
    )


def match_due_date(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    return (
        _match_date(snapshot.due_date, cond.op, cond.value, today),
        display(snapshot.due_date),
    )


def match_start_date(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    return (
        _match_date(snapshot.start_date, cond.op, cond.value, today),
        display(snapshot.start_date),
    )


def match_title(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    return (_match_text(snapshot.title, cond.op, cond.value), snapshot.title or None)


def match_description(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    return (
        _match_text(snapshot.description, cond.op, cond.value),
        (snapshot.description or None),
    )
