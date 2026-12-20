"""Custom-field API models: definitions, project settings and task values.

Definitions live in the workspace library; a project enables them with its
own required flag, default value and display order. Task values are carried
as typed JSON and validated by app.services.custom_fields against the field
definition.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, StringConstraints

from app.schemas.common import Name100
from app.vocabularies import CustomFieldType as CustomFieldType

#: Option ids are stable references stored in task values; only their
#: labels are meant to change. Kept URL-safe and bounded so they can appear
#: in query strings and MCP arguments unchanged.
OPTION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"

OptionId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=64, pattern=OPTION_ID_PATTERN
    ),
]


class CustomFieldOption(BaseModel):
    """One selectable option of a single- or multi-select field."""

    id: OptionId
    label: Name100
    color: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None


class CustomFieldCreate(BaseModel):
    name: Name100
    field_type: CustomFieldType
    description: str | None = None
    options: list[CustomFieldOption] = []


class CustomFieldPatch(BaseModel):
    """Mutable definition fields; the value type is deliberately immutable."""

    name: Name100 | None = None
    description: str | None = None
    options: list[CustomFieldOption] | None = None
    is_archived: bool | None = None


class CustomFieldRead(BaseModel):
    id: int
    workspace_id: int
    name: str
    field_type: CustomFieldType
    description: str | None
    options: list[CustomFieldOption]
    is_archived: bool
    created_at: datetime
    updated_at: datetime


class ProjectCustomFieldCreate(BaseModel):
    field_id: int
    is_required: bool = False
    default_value: Any = None


class ProjectCustomFieldPatch(BaseModel):
    """Project-local settings; explicit null clears the default value.

    Positioning uses stable field ids like status/task ordering: an explicit
    null anchor means head (after_field_id) or tail (before_field_id), and
    supplying both places the field between them.
    """

    is_required: bool | None = None
    default_value: Any = None
    after_field_id: int | None = None
    before_field_id: int | None = None


class ProjectCustomFieldRead(BaseModel):
    project_id: int
    field: CustomFieldRead
    is_required: bool
    default_value: Any = None
    position_key: str
    created_at: datetime
    updated_at: datetime


class TaskFieldQuery(BaseModel):
    """List-query custom-field filters (FastAPI flattens these into params).

    custom_field_id and custom_field_value pair positionally;
    custom_field_empty matches tasks with no value; custom_sort is exclusive
    with the generic sort parameter.
    """

    custom_field_id: list[int] = []
    custom_field_value: list[str] = []
    custom_field_empty: list[int] = []
    custom_sort: str | None = None


class CustomFieldValueInput(BaseModel):
    """One task field value write; null clears the value."""

    field_id: int
    value: Any = None


class TaskCustomFieldValueRead(BaseModel):
    field_id: int
    value: Any = None
