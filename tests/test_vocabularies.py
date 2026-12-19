"""Canonical task vocabularies: one declaration, every other name derived."""

from __future__ import annotations

from typing import cast, get_args

import pytest
from pydantic import ValidationError

from app import vocabularies
from app.errors import AppError
from app.models import TASK_CATEGORIES, TASK_PRIORITIES
from app.models import base as models_base
from app.schemas import common as schemas_common
from app.schemas import tasks as schemas_tasks
from app.schemas.statuses import StatusCreate
from app.schemas.tasks import TaskCreate
from app.services import saved_filters as saved_filter_service
from app.services.tasks import reads as task_reads
from app.vocabularies import DueFilter, StatusCategory, TaskPriority


def test_literals_and_tuples_agree() -> None:
    assert get_args(vocabularies.StatusCategory) == vocabularies.TASK_CATEGORIES
    assert get_args(vocabularies.TaskPriority) == vocabularies.TASK_PRIORITIES
    assert get_args(vocabularies.DueFilter) == vocabularies.DUE_FILTERS


def test_schema_aliases_are_the_canonical_literals() -> None:
    assert schemas_common.StatusCategory is vocabularies.StatusCategory
    assert schemas_tasks.TaskPriority is vocabularies.TaskPriority


def test_model_tuples_are_reexports() -> None:
    assert models_base.TASK_CATEGORIES is vocabularies.TASK_CATEGORIES
    assert models_base.TASK_PRIORITIES is vocabularies.TASK_PRIORITIES
    assert TASK_CATEGORIES is vocabularies.TASK_CATEGORIES
    assert TASK_PRIORITIES is vocabularies.TASK_PRIORITIES


def test_saved_filter_category_values_are_canonical() -> None:
    assert saved_filter_service._CATEGORY_VALUES is TASK_CATEGORIES


def test_due_filter_values_are_canonical() -> None:
    assert saved_filter_service.DUE_FILTERS is vocabularies.DUE_FILTERS
    assert task_reads.DUE_FILTERS is vocabularies.DUE_FILTERS


@pytest.mark.parametrize("category", vocabularies.TASK_CATEGORIES)
def test_status_create_accepts_every_category(category: StatusCategory) -> None:
    assert StatusCreate(name="Status", category=category).category == category


def test_status_create_rejects_unknown_category() -> None:
    with pytest.raises(ValidationError):
        StatusCreate(name="Status", category=cast(StatusCategory, "doing"))


@pytest.mark.parametrize("priority", vocabularies.TASK_PRIORITIES)
def test_task_create_accepts_every_priority(priority: TaskPriority) -> None:
    assert TaskCreate(title="Task", priority=priority).priority == priority


def test_task_create_rejects_unknown_priority() -> None:
    with pytest.raises(ValidationError):
        TaskCreate(title="Task", priority=cast(TaskPriority, "blocker"))


@pytest.mark.parametrize("category", vocabularies.TASK_CATEGORIES)
def test_validate_criteria_accepts_every_category(category: StatusCategory) -> None:
    assert saved_filter_service.validate_criteria({"status_category": category}) == {
        "status_category": category
    }


def test_validate_criteria_rejects_unknown_category() -> None:
    with pytest.raises(AppError) as caught:
        saved_filter_service.validate_criteria({"status_category": "doing"})
    assert caught.value.status == 422


@pytest.mark.parametrize("due", get_args(DueFilter))
def test_validate_criteria_accepts_every_due_filter(due: DueFilter) -> None:
    assert saved_filter_service.validate_criteria({"due": due}) == {"due": due}


def test_validate_criteria_rejects_unknown_due_filter() -> None:
    with pytest.raises(AppError) as caught:
        saved_filter_service.validate_criteria({"due": "someday"})
    assert caught.value.status == 422
