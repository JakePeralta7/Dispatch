"""Canonical task vocabularies: one declaration per enum domain.

The Literal is the API contract; the tuple is the DB/validation form.
Every other declaration derives from these two names.
"""

from __future__ import annotations

from typing import Literal, get_args

StatusCategory = Literal["todo", "in_progress", "done"]
TaskPriority = Literal["none", "low", "medium", "high", "urgent"]

TASK_CATEGORIES: tuple[StatusCategory, ...] = get_args(StatusCategory)
TASK_PRIORITIES: tuple[TaskPriority, ...] = get_args(TaskPriority)
