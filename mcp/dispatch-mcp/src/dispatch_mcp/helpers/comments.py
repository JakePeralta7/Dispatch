"""Task comment read tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    deleted,
    destructive_gate,
    paged_all,
    require_mutable,
    write,
)
from dispatch_mcp.operations import Operations
from dispatch_mcp.results import DeletedResult, ListResult, object_value
from dispatch_mcp.schema import (
    CommentId,
    Confirm,
    DestructiveDryRun,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    TaskId,
)


@runtime.dispatch_errors
def do_list_task_comments(
    client: DispatchClient, task_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /tasks/{id}/comments is unpaginated server-side, oldest first.
    return paged_all(client, "GET", f"/tasks/{task_id}/comments", page=page, limit=limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_task_comments(task_id: TaskId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a task's comments, oldest first (paginated ListResult)."""
    return do_list_task_comments(runtime.get_client(), task_id, page, limit)


@runtime.dispatch_errors
def do_create_comment(
    client: DispatchClient,
    task_id: int,
    body_json: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {}
        if body_json is not None:
            body["body_json"] = body_json
        return object_value(
            client.execute(
                Operations.COMMENTS_CREATE,
                path_params={"task_id": task_id},
                body=body,
            ).data
        )

    return idempotency.run(
        "create_comment",
        idempotency_key,
        {"task_id": task_id, "body_json": body_json},
        call,
    )


@runtime.dispatch_errors
def do_update_comment(
    client: DispatchClient,
    comment_id: int,
    body_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    require_mutable("update_comment", body_json=body_json)
    body: dict[str, Any] = {}
    if body_json is not None:
        body["body_json"] = body_json
    return write(client, "PATCH", f"/comments/{comment_id}", json=body)


def _delete_comment_plan(comment_id: int) -> safety.Plan:
    return safety.Plan(
        tool="delete_comment",
        action="soft-delete comment",
        arguments={"comment_id": comment_id},
        target={"comment_id": comment_id},
        note=(
            "No single-comment GET exists, so only the id is previewed; use "
            "list_task_comments(task_id) to read the body first."
        ),
    )


@runtime.dispatch_errors
def do_delete_comment(
    client: DispatchClient,
    comment_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_comment",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_comment_plan(comment_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/comments/{comment_id}")


def _register_create_comment() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_comment(
        task_id: TaskId,
        body_json: dict[str, Any] | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Post a comment on a task; editor JSON is the body (returns comment)."""
        return do_create_comment(runtime.get_client(), task_id, body_json, idempotency_key)


def _register_update_comment() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_comment(
        comment_id: CommentId, body_json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Replace a comment body (author only; returns comment)."""
        return do_update_comment(runtime.get_client(), comment_id, body_json)


def _register_delete_comment() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_comment(
        comment_id: CommentId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Soft-delete a comment; dry_run previews, confirm=true applies."""
        return do_delete_comment(runtime.get_client(), comment_id, confirm, dry_run, plan_token)


_WRITE_REGISTRARS = (
    _register_create_comment,
    _register_update_comment,
    _register_delete_comment,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_create_comment",
    "do_delete_comment",
    "do_list_task_comments",
    "do_update_comment",
    "list_task_comments",
    "register_writes",
]
