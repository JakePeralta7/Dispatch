"""Recurrence request/response models (the documented RRULE subset)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field

from app.vocabularies import RecurrenceFrequency as RecurrenceFrequency

RuleTimezone = Annotated[str, Field(min_length=1, max_length=64)]


class RecurrenceInput(BaseModel):
    """A rule as structured parts, or as one supported RRULE string.

    When ``rrule`` is present it wins over the loose parts (``timezone`` is
    still applied). Validation happens in the service so an unsupported part
    is a field-level 422, never a silent reinterpretation.
    """

    rrule: Annotated[str, Field(max_length=500)] | None = None
    freq: RecurrenceFrequency | None = None
    interval: Annotated[int, Field(ge=1, le=365)] = 1
    weekdays: list[Annotated[int, Field(ge=1, le=7)]] | None = None
    month_days: list[Annotated[int, Field(ge=1, le=31)]] | None = None
    until_date: date | None = None
    timezone: RuleTimezone = "UTC"


class RecurrenceUpsert(RecurrenceInput):
    """Create/replace a rule; ``version`` is the task's optimistic lock."""

    version: int


class RecurrenceRead(BaseModel):
    id: int
    task_id: int
    project_id: int
    freq: RecurrenceFrequency
    interval: int
    weekdays: list[int]
    month_days: list[int]
    until_date: date | None
    timezone: str
    is_active: bool
    rrule: str
    version: int
    created_at: datetime
    updated_at: datetime
