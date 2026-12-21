"""Form tools: project intake builder, public-link lifecycle and submissions.

A form belongs to one project: ordered question fields (title, description or
an enabled custom field), task defaults, an optional capability link and the
submission history that links each intake to the task it created. The public
link's plaintext token is returned only by create/regenerate; reads carry the
prefix and a has-token flag.

Every tool follows the Dispatch MCP conventions: honest annotations, strict
schemas, fenced output from runtime.tool, expected updated_at preconditions on
updates and dry-run/plan-token gates on destructive deletes.
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_all,
    paged_offset,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    FormId,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
)

TaskPriority = Literal["none", "low", "medium", "high", "urgent"]
FormFieldKind = Literal["title", "description", "custom_field"]

#: Nullable FormPatch members a caller may clear explicitly.
CLEARABLE_FORM_FIELDS = frozenset(
    {
        "description",
        "expires_at",
        "submission_limit",
        "redirect_url",
        "default_title",
        "default_description",
        "default_assignee_id",
        "default_due_days",
    }
)


class FormFieldInput(TypedDict):
    """One builder question (position in the list is the display order)."""

    kind: FormFieldKind
    id: NotRequired[int]
    custom_field_id: NotRequired[int]
    label: NotRequired[str]
    help_text: NotRequired[str]
    is_required: NotRequired[bool]


class FormAnswerInput(TypedDict):
    """One answer: a field id from the form read plus its value."""

    field_id: int
    value: NotRequired[Any]


class FormAttachmentInput(TypedDict):
    """One inline attachment for an internal submission."""

    filename: str
    data_base64: str
    content_type: NotRequired[str | None]


# --- reads -------------------------------------------------------------------


@runtime.dispatch_errors
def do_list_forms(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    return paged_all(client, "GET", f"/projects/{project_id}/forms", page=page, limit=limit)


@runtime.dispatch_errors
def do_get_form(client: DispatchClient, project_id: int, form_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}/forms/{form_id}")


@runtime.dispatch_errors
def do_list_form_submissions(
    client: DispatchClient,
    project_id: int,
    form_id: int,
    page: int = 1,
    limit: int = 50,
) -> ListResult:
    return paged_offset(
        client,
        "GET",
        f"/projects/{project_id}/forms/{form_id}/submissions",
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_form_submission(
    client: DispatchClient, project_id: int, form_id: int, submission_id: int
) -> dict[str, Any]:
    return one(
        client,
        "GET",
        f"/projects/{project_id}/forms/{form_id}/submissions/{submission_id}",
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def list_forms(
    project_id: ProjectId, page: Page = 1, limit: Limit = 50, *, detail: Detail = "detailed"
) -> ListResult:
    """List a project's intake forms (paginated ListResult)."""
    return do_list_forms(runtime.get_client(), project_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_form(
    project_id: ProjectId, form_id: FormId, *, detail: Detail = "detailed"
) -> dict[str, Any]:
    """Get one form with its ordered builder fields and defaults."""
    return do_get_form(runtime.get_client(), project_id, form_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_form_submissions(
    project_id: ProjectId,
    form_id: FormId,
    page: Page = 1,
    limit: Limit = 50,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List a form's submission history, newest first (created task links)."""
    return do_list_form_submissions(runtime.get_client(), project_id, form_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_form_submission(
    project_id: ProjectId,
    form_id: FormId,
    submission_id: int,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one submission with its stored answers and created-task link."""
    return do_get_form_submission(runtime.get_client(), project_id, form_id, submission_id)


# --- writes ------------------------------------------------------------------


@runtime.dispatch_errors
def do_create_form(
    client: DispatchClient,
    project_id: int,
    name: str,
    fields: list[FormFieldInput],
    description: str | None = None,
    is_active: bool = True,
    expires_at: str | None = None,
    submission_limit: int | None = None,
    confirmation_message: str | None = None,
    redirect_url: str | None = None,
    default_title: str | None = None,
    default_description: str | None = None,
    default_priority: TaskPriority = "none",
    default_assignee_id: int | None = None,
    default_tag_ids: list[int] | None = None,
    default_due_days: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name,
        "fields": fields,
        "is_active": is_active,
        "default_priority": default_priority,
    }
    if description is not None:
        body["description"] = description
    if expires_at is not None:
        body["expires_at"] = expires_at
    if submission_limit is not None:
        body["submission_limit"] = submission_limit
    if confirmation_message is not None:
        body["confirmation_message"] = confirmation_message
    if redirect_url is not None:
        body["redirect_url"] = redirect_url
    if default_title is not None:
        body["default_title"] = default_title
    if default_description is not None:
        body["default_description"] = default_description
    if default_assignee_id is not None:
        body["default_assignee_id"] = default_assignee_id
    if default_tag_ids is not None:
        body["default_tag_ids"] = default_tag_ids
    if default_due_days is not None:
        body["default_due_days"] = default_due_days
    return idempotency.run(
        "create_form",
        idempotency_key,
        {"project_id": project_id, **body},
        lambda: write(client, "POST", f"/projects/{project_id}/forms", json=body),
    )


@runtime.dispatch_errors
def do_update_form(
    client: DispatchClient,
    project_id: int,
    form_id: int,
    name: str | None = None,
    description: str | None = None,
    fields: list[FormFieldInput] | None = None,
    is_active: bool | None = None,
    expires_at: str | None = None,
    submission_limit: int | None = None,
    confirmation_message: str | None = None,
    redirect_url: str | None = None,
    default_title: str | None = None,
    default_description: str | None = None,
    default_priority: TaskPriority | None = None,
    default_assignee_id: int | None = None,
    default_tag_ids: list[int] | None = None,
    default_due_days: int | None = None,
    clear: list[str] | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    clear_names = list(dict.fromkeys(clear or []))
    unknown = [item for item in clear_names if item not in CLEARABLE_FORM_FIELDS]
    if unknown:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT",
            f"update_form: cannot clear {unknown}; clearable members are "
            f"{sorted(CLEARABLE_FORM_FIELDS)}",
        )
    require_mutable(
        "update_form",
        name=name,
        description=description,
        fields=fields,
        is_active=is_active,
        expires_at=expires_at,
        submission_limit=submission_limit,
        confirmation_message=confirmation_message,
        redirect_url=redirect_url,
        default_title=default_title,
        default_description=default_description,
        default_priority=default_priority,
        default_assignee_id=default_assignee_id,
        default_tag_ids=default_tag_ids,
        default_due_days=default_due_days,
        clear=clear_names or None,
    )
    if expected_updated_at is not None:
        check_updated_at(do_get_form(client, project_id, form_id), expected_updated_at, "form")
    direct = {
        "name": name,
        "description": description,
        "fields": fields,
        "is_active": is_active,
        "expires_at": expires_at,
        "submission_limit": submission_limit,
        "confirmation_message": confirmation_message,
        "redirect_url": redirect_url,
        "default_title": default_title,
        "default_description": default_description,
        "default_priority": default_priority,
        "default_assignee_id": default_assignee_id,
        "default_tag_ids": default_tag_ids,
        "default_due_days": default_due_days,
    }
    overlap = sorted(name for name in clear_names if direct.get(name) is not None)
    if overlap:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT",
            f"update_form: pass a value or clear it, not both ({overlap})",
        )
    body: dict[str, Any] = {key: value for key, value in direct.items() if value is not None}
    body.update(dict.fromkeys(clear_names))
    return write(client, "PATCH", f"/projects/{project_id}/forms/{form_id}", json=body)


def _delete_form_plan(client: DispatchClient, project_id: int, form_id: int) -> safety.Plan:
    row = do_get_form(client, project_id, form_id)
    return safety.Plan(
        tool="delete_form",
        action="delete form",
        arguments={"project_id": project_id, "form_id": form_id},
        target={
            "project_id": project_id,
            **{
                key: row[key]
                for key in (
                    "id",
                    "name",
                    "is_active",
                    "submission_count",
                    "has_public_token",
                    "updated_at",
                )
                if row.get(key) is not None
            },
        },
        note="Submission history is deleted with the form; created tasks are kept.",
    )


@runtime.dispatch_errors
def do_delete_form(
    client: DispatchClient,
    project_id: int,
    form_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_form",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_form_plan(client, project_id, form_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/forms/{form_id}")


@runtime.dispatch_errors
def do_regenerate_form_token(
    client: DispatchClient, project_id: int, form_id: int
) -> dict[str, Any]:
    return write(client, "POST", f"/projects/{project_id}/forms/{form_id}/token")


@runtime.dispatch_errors
def do_revoke_form_token(client: DispatchClient, project_id: int, form_id: int) -> DeletedResult:
    return deleted(client, "DELETE", f"/projects/{project_id}/forms/{form_id}/token")


@runtime.dispatch_errors
def do_submit_form(
    client: DispatchClient,
    project_id: int,
    form_id: int,
    values: list[FormAnswerInput],
    attachments: list[FormAttachmentInput] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"values": values}
    if attachments:
        body["attachments"] = attachments
    return write(
        client,
        "POST",
        f"/projects/{project_id}/forms/{form_id}/submissions",
        json=body,
    )


# --- write registration ------------------------------------------------------


def _register_create_form() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_form(
        project_id: ProjectId,
        name: str,
        fields: list[FormFieldInput],
        description: str | None = None,
        is_active: bool = True,
        expires_at: str | None = None,
        submission_limit: int | None = None,
        confirmation_message: str | None = None,
        redirect_url: str | None = None,
        default_title: str | None = None,
        default_description: str | None = None,
        default_priority: TaskPriority = "none",
        default_assignee_id: int | None = None,
        default_tag_ids: list[int] | None = None,
        default_due_days: int | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create an intake form and mint its public token (returned once)."""
        return do_create_form(
            runtime.get_client(),
            project_id,
            name,
            fields,
            description,
            is_active,
            expires_at,
            submission_limit,
            confirmation_message,
            redirect_url,
            default_title,
            default_description,
            default_priority,
            default_assignee_id,
            default_tag_ids,
            default_due_days,
            idempotency_key,
        )


def _register_update_form() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_form(
        project_id: ProjectId,
        form_id: FormId,
        name: str | None = None,
        description: str | None = None,
        fields: list[FormFieldInput] | None = None,
        is_active: bool | None = None,
        expires_at: str | None = None,
        submission_limit: int | None = None,
        confirmation_message: str | None = None,
        redirect_url: str | None = None,
        default_title: str | None = None,
        default_description: str | None = None,
        default_priority: TaskPriority | None = None,
        default_assignee_id: int | None = None,
        default_tag_ids: list[int] | None = None,
        default_due_days: int | None = None,
        clear: list[str] | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Edit a form (>=1 field); fields replaces the ordered list, clear nulls."""
        return do_update_form(
            runtime.get_client(),
            project_id,
            form_id,
            name,
            description,
            fields,
            is_active,
            expires_at,
            submission_limit,
            confirmation_message,
            redirect_url,
            default_title,
            default_description,
            default_priority,
            default_assignee_id,
            default_tag_ids,
            default_due_days,
            clear,
            expected_updated_at,
        )


def _register_delete_form() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_form(
        project_id: ProjectId,
        form_id: FormId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a form and its submissions; dry_run previews, confirm applies."""
        return do_delete_form(
            runtime.get_client(), project_id, form_id, confirm, dry_run, plan_token
        )


def _register_regenerate_form_token() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def regenerate_form_token(project_id: ProjectId, form_id: FormId) -> dict[str, Any]:
        """Replace the public token; the old link stops working (returned once)."""
        return do_regenerate_form_token(runtime.get_client(), project_id, form_id)


def _register_revoke_form_token() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def revoke_form_token(project_id: ProjectId, form_id: FormId) -> DeletedResult:
        """Revoke the public link (idempotent); it becomes a 404."""
        return do_revoke_form_token(runtime.get_client(), project_id, form_id)


def _register_submit_form() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def submit_form(
        project_id: ProjectId,
        form_id: FormId,
        values: list[FormAnswerInput],
        attachments: list[FormAttachmentInput] | None = None,
    ) -> dict[str, Any]:
        """Submit a form as the caller, creating a task (returns the submission)."""
        return do_submit_form(runtime.get_client(), project_id, form_id, values, attachments)


_WRITE_REGISTRARS = (
    _register_create_form,
    _register_update_form,
    _register_delete_form,
    _register_regenerate_form_token,
    _register_revoke_form_token,
    _register_submit_form,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "CLEARABLE_FORM_FIELDS",
    "FormAnswerInput",
    "FormAttachmentInput",
    "FormFieldInput",
    "do_create_form",
    "do_delete_form",
    "do_get_form",
    "do_get_form_submission",
    "do_list_form_submissions",
    "do_list_forms",
    "do_regenerate_form_token",
    "do_revoke_form_token",
    "do_submit_form",
    "do_update_form",
    "get_form",
    "get_form_submission",
    "list_form_submissions",
    "list_forms",
    "register_writes",
]
