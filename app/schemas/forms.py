"""Form API models: builder documents, public intake and submission history.

A form is project-scoped. Its builder document is the ordered field list plus
task defaults; the public projection deliberately carries only what an
anonymous submitter needs (name, description, confirmation message and the
question fields), never project ids/names, members, defaults or task data.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    Field,
    StringConstraints,
    model_validator,
)

from app.schemas.common import Name150, Title500
from app.schemas.custom_fields import CustomFieldOption
from app.schemas.tasks import TaskPriority
from app.vocabularies import CustomFieldType

#: Question kinds in the builder: built-in task fields or one enabled project
#: custom field. Assignee/tag/priority/due are form-level defaults, not public
#: questions (they would leak workspace members or labels).
FormFieldKind = Literal["title", "description", "custom_field"]

#: Hard caps shared by the schema and service.
MAX_FORM_FIELDS = 50
MAX_FORM_ANSWERS = 100
MAX_FORM_DESCRIPTION = 10_000
MAX_FORM_HELP_TEXT = 2_000
MAX_FORM_CONFIRMATION = 2_000
MAX_FORM_ATTACHMENTS = 5

#: Aware timestamps only, normalized to UTC so PATCH and a later GET agree.
ExpiresAt = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]

HelpText = Annotated[str, StringConstraints(max_length=MAX_FORM_HELP_TEXT)]
FormDescription = Annotated[str, StringConstraints(max_length=MAX_FORM_DESCRIPTION)]
ConfirmationMessage = Annotated[str, StringConstraints(max_length=MAX_FORM_CONFIRMATION)]


class FormFieldInput(BaseModel):
    """One builder field: an existing id updates it, a new one is appended.

    The position in the list is the display order; omitting an existing id
    from a submitted list deletes that field. Label defaults are resolved by
    the service from the custom-field definition.
    """

    id: int | None = None
    kind: FormFieldKind
    custom_field_id: int | None = None
    label: Name150 | None = None
    help_text: HelpText | None = None
    is_required: bool = False

    @model_validator(mode="after")
    def _custom_field_required_for_kind(self) -> Self:
        if self.kind == "custom_field" and self.custom_field_id is None:
            raise ValueError("custom_field_id is required for a custom_field question")
        if self.kind != "custom_field" and self.custom_field_id is not None:
            raise ValueError("custom_field_id is only valid for a custom_field question")
        return self


class FormDefaultsInput(BaseModel):
    """Task defaults applied to every submission (not shown on the public form)."""

    default_title: Title500 | None = None
    default_description: FormDescription | None = None
    default_priority: TaskPriority = "none"
    default_assignee_id: int | None = None
    default_tag_ids: list[int] = Field(default_factory=list, max_length=100)
    default_due_days: Annotated[int, Field(ge=0, le=3650)] | None = None


class FormCreate(FormDefaultsInput):
    name: Name150
    description: str | None = Field(default=None, max_length=5_000)
    fields: list[FormFieldInput] = Field(min_length=1, max_length=MAX_FORM_FIELDS)
    is_active: bool = True
    expires_at: ExpiresAt | None = None
    submission_limit: Annotated[int, Field(gt=0, le=100_000)] | None = None
    confirmation_message: ConfirmationMessage = "Thanks! Your request was received."
    redirect_url: Annotated[str, StringConstraints(max_length=500)] | None = None


class FormPatch(BaseModel):
    """Partial update; an explicit null clears a nullable member.

    ``fields`` replaces the whole ordered list when supplied.
    """

    name: Name150 | None = None
    description: str | None = Field(default=None, max_length=5_000)
    fields: list[FormFieldInput] | None = Field(
        default=None, min_length=1, max_length=MAX_FORM_FIELDS
    )
    is_active: bool | None = None
    expires_at: ExpiresAt | None = None
    submission_limit: Annotated[int, Field(gt=0, le=100_000)] | None = None
    confirmation_message: ConfirmationMessage | None = None
    redirect_url: Annotated[str, StringConstraints(max_length=500)] | None = None
    default_title: Title500 | None = None
    default_description: FormDescription | None = None
    default_priority: TaskPriority | None = None
    default_assignee_id: int | None = None
    default_tag_ids: list[int] | None = Field(default=None, max_length=100)
    default_due_days: Annotated[int, Field(ge=0, le=3650)] | None = None


class FormFieldRead(BaseModel):
    id: int
    kind: FormFieldKind
    custom_field_id: int | None
    label: str
    help_text: str | None
    is_required: bool
    position_key: str
    #: Definition metadata for custom_field questions (null for built-ins).
    field_type: CustomFieldType | None = None
    options: list[CustomFieldOption] = []


class FormRead(BaseModel):
    id: int
    project_id: int
    name: str
    description: str | None
    is_active: bool
    has_public_token: bool
    public_token_prefix: str | None
    token_created_at: datetime | None
    public_token_last_used_at: datetime | None
    expires_at: datetime | None
    submission_limit: int | None
    submission_count: int
    confirmation_message: str
    redirect_url: str | None
    default_title: str | None
    default_description: str | None
    default_priority: TaskPriority
    default_assignee_id: int | None
    default_tag_ids: list[int]
    default_due_days: int | None
    fields: list[FormFieldRead]
    created_by_id: int | None
    created_at: datetime
    updated_at: datetime


class FormCreated(FormRead):
    """Create response: the form plus the one-time public token."""

    public_token: str | None = None
    public_path: str | None = None


class FormTokenRead(BaseModel):
    """Regenerate response: the new token is returned exactly once."""

    public_token: str
    public_path: str
    token_prefix: str
    token_created_at: datetime


class FormAnswerInput(BaseModel):
    """One answer to one builder field (field ids come from the form read)."""

    field_id: int
    value: Any = None


class FormAttachmentInput(BaseModel):
    """One inline attachment on an internal submission (base64 bytes).

    The JSON route keeps the typed client/MCP contract; the service decodes,
    enforces the instance size cap and stores the file with the task.
    """

    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    content_type: Annotated[str, StringConstraints(max_length=100)] | None = None
    data_base64: Annotated[str, StringConstraints(min_length=1)]


class FormSubmit(BaseModel):
    """Internal submission body (authenticated project member)."""

    values: list[FormAnswerInput] = Field(default_factory=list, max_length=MAX_FORM_ANSWERS)
    attachments: list[FormAttachmentInput] = Field(
        default_factory=list, max_length=MAX_FORM_ATTACHMENTS
    )


class FormSubmissionRead(BaseModel):
    id: int
    form_id: int
    task_id: int | None
    task_key: str | None
    source: Literal["public", "internal"]
    status: Literal["accepted", "spam"]
    values: dict[str, Any]
    submitted_by_id: int | None
    created_at: datetime


# --- public projection -------------------------------------------------------


class PublicFormField(BaseModel):
    """A question as an anonymous submitter sees it (no workspace ids)."""

    id: int
    kind: FormFieldKind
    label: str
    help_text: str | None
    is_required: bool
    field_type: CustomFieldType | None = None
    options: list[CustomFieldOption] = []


class PublicFormRead(BaseModel):
    """Sanitized public form: no project, member, default or task details."""

    name: str
    description: str | None
    confirmation_message: str
    fields: list[PublicFormField]


class PublicFormSubmitRead(BaseModel):
    """Confirmation shown after a public submission (never the task)."""

    submitted: bool = True
    confirmation_message: str
    redirect_url: str | None = None
