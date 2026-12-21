"""Project overview and status-update tools.

Read tools (registered at import) expose the overview, its status history
and one update's discussion. Write tools (registered by ``register_writes``)
edit the overview, manage resource links and the status-update lifecycle,
and mirror the API's version/authorization rules -- the API remains the
authority; the MCP only adds preview/confirm gates for deletes.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    all_rows,
    check_updated_at,
    deleted,
    destructive_gate,
    one,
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
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
)

ResourceId = Annotated[int, Field(description="Project resource link id.", ge=1)]
StatusUpdateId = Annotated[int, Field(description="Project status update id.", ge=1)]
CommentIdArg = Annotated[int, Field(description="Status-update comment id.", ge=1)]
StatusState = Literal["on_track", "at_risk", "off_track", "on_hold", "complete"]
KeyFacts = Annotated[
    list[dict[str, str]],
    Field(
        description='Key facts as [{"label": ..., "value": ...}] (replaces the list).',
        max_length=50,
    ),
]
OverviewVersion = Annotated[
    int,
    Field(description="Expected overview version; a stale value fails with CONFLICT.", ge=1),
]
StatusUpdateVersion = Annotated[
    int,
    Field(description="Expected status-update version; a stale value fails with CONFLICT.", ge=1),
]


@runtime.dispatch_errors
def do_get_project_overview(client: DispatchClient, project_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}/overview")


@runtime.tool(annotations=runtime.READ_ONLY)
def get_project_overview(project_id: ProjectId, *, detail: Detail = "detailed") -> dict[str, Any]:
    """Get a project's overview: brief, key facts, resources and health chip."""
    return do_get_project_overview(runtime.get_client(), project_id)


@runtime.dispatch_errors
def do_list_project_status_updates(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    return paged_offset(
        client, "GET", f"/projects/{project_id}/status-updates", page=page, limit=limit
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def list_project_status_updates(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 50,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List a project's status-update history, newest first (paginated)."""
    return do_list_project_status_updates(runtime.get_client(), project_id, page, limit)


@runtime.dispatch_errors
def do_get_project_status_update(
    client: DispatchClient, project_id: int, update_id: int
) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}/status-updates/{update_id}")


@runtime.tool(annotations=runtime.READ_ONLY)
def get_project_status_update(
    project_id: ProjectId, update_id: StatusUpdateId, *, detail: Detail = "detailed"
) -> dict[str, Any]:
    """Get one project status update by id (status-update object)."""
    return do_get_project_status_update(runtime.get_client(), project_id, update_id)


@runtime.dispatch_errors
def do_list_status_update_comments(
    client: DispatchClient, project_id: int, update_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    return paged_offset(
        client,
        "GET",
        f"/projects/{project_id}/status-updates/{update_id}/comments",
        page=page,
        limit=limit,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def list_status_update_comments(
    project_id: ProjectId,
    update_id: StatusUpdateId,
    page: Page = 1,
    limit: Limit = 50,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List the discussion on one status update, oldest first (paginated)."""
    return do_list_status_update_comments(runtime.get_client(), project_id, update_id, page, limit)


@runtime.dispatch_errors
def do_update_project_overview(
    client: DispatchClient,
    project_id: int,
    brief_json: dict[str, Any] | None = None,
    key_facts: list[dict[str, str]] | None = None,
    clear_brief_json: bool = False,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_project_overview",
        brief_json=brief_json,
        key_facts=key_facts,
        clear_brief_json=clear_brief_json or None,
    )
    current = None
    if expected_updated_at is not None or version is None:
        current = one(client, "GET", f"/projects/{project_id}/overview")
    if expected_updated_at is not None and current is not None:
        check_updated_at(current, expected_updated_at, "project overview")
    body: dict[str, Any] = {}
    if clear_brief_json:
        body["brief_json"] = None
    elif brief_json is not None:
        body["brief_json"] = brief_json
    if key_facts is not None:
        body["key_facts"] = key_facts
    # The API requires the optimistic token; omitting it here means "current".
    resolved_version = version
    if resolved_version is None:
        assert current is not None  # fetched above when version is None
        resolved_version = int(current["version"])
    body["version"] = resolved_version
    return write(client, "PATCH", f"/projects/{project_id}/overview", json=body)


@runtime.dispatch_errors
def do_add_project_resource(
    client: DispatchClient,
    project_id: int,
    label: str,
    url: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        return write(
            client,
            "POST",
            f"/projects/{project_id}/overview/resources",
            json={"label": label, "url": url},
        )

    return idempotency.run(
        "add_project_resource",
        idempotency_key,
        {"project_id": project_id, "label": label, "url": url},
        call,
    )


@runtime.dispatch_errors
def do_update_project_resource(
    client: DispatchClient,
    project_id: int,
    resource_id: int,
    label: str | None = None,
    url: str | None = None,
) -> dict[str, Any]:
    require_mutable("update_project_resource", label=label, url=url)
    body: dict[str, Any] = {}
    if label is not None:
        body["label"] = label
    if url is not None:
        body["url"] = url
    return write(
        client,
        "PATCH",
        f"/projects/{project_id}/overview/resources/{resource_id}",
        json=body,
    )


@runtime.dispatch_errors
def do_reorder_project_resources(
    client: DispatchClient, project_id: int, resource_ids: list[int]
) -> dict[str, Any]:
    return write(
        client,
        "PUT",
        f"/projects/{project_id}/overview/resources/order",
        json={"resource_ids": resource_ids},
    )


def _delete_resource_plan(client: DispatchClient, project_id: int, resource_id: int) -> safety.Plan:
    overview = one(client, "GET", f"/projects/{project_id}/overview")
    resource = next(
        (row for row in overview.get("resources", []) if row.get("id") == resource_id),
        None,
    )
    if resource is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"resource {resource_id} is not on project {project_id}"
        )
    return safety.Plan(
        tool="delete_project_resource",
        action="delete project resource link",
        arguments={"project_id": project_id, "resource_id": resource_id},
        target={
            key: resource[key] for key in ("id", "label", "url") if resource.get(key) is not None
        },
    )


@runtime.dispatch_errors
def do_delete_project_resource(
    client: DispatchClient,
    project_id: int,
    resource_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_project_resource",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_resource_plan(client, project_id, resource_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/overview/resources/{resource_id}")


@runtime.dispatch_errors
def do_create_project_status_update(
    client: DispatchClient,
    project_id: int,
    state: str,
    title: str,
    body_json: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"state": state, "title": title}
        if body_json is not None:
            body["body_json"] = body_json
        return write(client, "POST", f"/projects/{project_id}/status-updates", json=body)

    return idempotency.run(
        "create_project_status_update",
        idempotency_key,
        {"project_id": project_id, "state": state, "title": title, "body_json": body_json},
        call,
    )


@runtime.dispatch_errors
def do_update_project_status_update(
    client: DispatchClient,
    project_id: int,
    update_id: int,
    state: str | None = None,
    title: str | None = None,
    body_json: dict[str, Any] | None = None,
    clear_body_json: bool = False,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_project_status_update",
        state=state,
        title=title,
        body_json=body_json,
        clear_body_json=clear_body_json or None,
    )
    path = f"/projects/{project_id}/status-updates/{update_id}"
    current = None
    if expected_updated_at is not None or version is None:
        current = one(client, "GET", path)
    if expected_updated_at is not None and current is not None:
        check_updated_at(current, expected_updated_at, "status update")
    body: dict[str, Any] = {}
    if state is not None:
        body["state"] = state
    if title is not None:
        body["title"] = title
    if clear_body_json:
        body["body_json"] = None
    elif body_json is not None:
        body["body_json"] = body_json
    # The API requires the optimistic token; omitting it here means "current".
    resolved_version = version
    if resolved_version is None:
        assert current is not None  # fetched above when version is None
        resolved_version = int(current["version"])
    body["version"] = resolved_version
    return write(client, "PATCH", path, json=body)


def _delete_status_update_plan(
    client: DispatchClient, project_id: int, update_id: int
) -> safety.Plan:
    update = one(client, "GET", f"/projects/{project_id}/status-updates/{update_id}")
    return safety.Plan(
        tool="delete_project_status_update",
        action="delete project status update and its discussion",
        arguments={"project_id": project_id, "update_id": update_id},
        target={
            key: update[key]
            for key in ("id", "state", "title", "author_id", "version", "updated_at")
            if update.get(key) is not None
        },
    )


@runtime.dispatch_errors
def do_delete_project_status_update(
    client: DispatchClient,
    project_id: int,
    update_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_project_status_update",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_status_update_plan(client, project_id, update_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/status-updates/{update_id}")


@runtime.dispatch_errors
def do_add_status_update_comment(
    client: DispatchClient,
    project_id: int,
    update_id: int,
    body_json: dict[str, Any],
    parent_comment_id: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"body_json": body_json}
        if parent_comment_id is not None:
            body["parent_comment_id"] = parent_comment_id
        return write(
            client,
            "POST",
            f"/projects/{project_id}/status-updates/{update_id}/comments",
            json=body,
        )

    return idempotency.run(
        "add_status_update_comment",
        idempotency_key,
        {
            "project_id": project_id,
            "update_id": update_id,
            "body_json": body_json,
            "parent_comment_id": parent_comment_id,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_status_update_comment(
    client: DispatchClient,
    project_id: int,
    update_id: int,
    comment_id: int,
    body_json: dict[str, Any],
) -> dict[str, Any]:
    return write(
        client,
        "PATCH",
        f"/projects/{project_id}/status-updates/{update_id}/comments/{comment_id}",
        json={"body_json": body_json},
    )


@runtime.dispatch_errors
def do_delete_status_update_comment(
    client: DispatchClient,
    project_id: int,
    update_id: int,
    comment_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    path = f"/projects/{project_id}/status-updates/{update_id}/comments/{comment_id}"

    def plan() -> safety.Plan:
        rows = all_rows(
            client,
            "GET",
            f"/projects/{project_id}/status-updates/{update_id}/comments",
        )
        comment = next((row for row in rows if row.get("id") == comment_id), None)
        if comment is None:
            raise runtime.DispatchMcpError(
                "NOT_FOUND",
                f"comment {comment_id} is not on status update {update_id}",
            )
        return safety.Plan(
            tool="delete_status_update_comment",
            action="soft-delete status-update comment and its replies",
            arguments={
                "project_id": project_id,
                "update_id": update_id,
                "comment_id": comment_id,
            },
            target={
                key: comment[key]
                for key in ("id", "author_id", "parent_comment_id", "created_at")
                if comment.get(key) is not None
            },
            note=(
                "Soft delete: the comment and its replies disappear from the "
                "discussion; rows are kept."
            ),
        )

    gate = destructive_gate(
        "delete_status_update_comment",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=plan,
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", path)


def _register_update_project_overview() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_project_overview(
        project_id: ProjectId,
        brief_json: dict[str, Any] | None = None,
        key_facts: KeyFacts | None = None,
        clear_brief_json: bool = False,
        version: OverviewVersion | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a project overview (>=1 field); version defaults to current."""
        return do_update_project_overview(
            runtime.get_client(),
            project_id,
            brief_json,
            key_facts,
            clear_brief_json,
            version,
            expected_updated_at,
        )


def _register_add_project_resource() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def add_project_resource(
        project_id: ProjectId,
        label: str,
        url: str,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Add a resource link (absolute http(s) URL only) to the overview."""
        return do_add_project_resource(
            runtime.get_client(), project_id, label, url, idempotency_key
        )


def _register_update_project_resource() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_project_resource(
        project_id: ProjectId,
        resource_id: ResourceId,
        label: str | None = None,
        url: str | None = None,
    ) -> dict[str, Any]:
        """Rename or re-target a resource link (>=1 field)."""
        return do_update_project_resource(runtime.get_client(), project_id, resource_id, label, url)


def _register_reorder_project_resources() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def reorder_project_resources(project_id: ProjectId, resource_ids: list[int]) -> dict[str, Any]:
        """Rewrite the resource order from the complete id permutation."""
        return do_reorder_project_resources(runtime.get_client(), project_id, resource_ids)


def _register_delete_project_resource() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_project_resource(
        project_id: ProjectId,
        resource_id: ResourceId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a resource link; dry_run first, then confirm."""
        return do_delete_project_resource(
            runtime.get_client(), project_id, resource_id, confirm, dry_run, plan_token
        )


def _register_create_project_status_update() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_project_status_update(
        project_id: ProjectId,
        state: StatusState,
        title: str,
        body_json: dict[str, Any] | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Post a project status update (state + title + optional rich body)."""
        return do_create_project_status_update(
            runtime.get_client(), project_id, state, title, body_json, idempotency_key
        )


def _register_update_project_status_update() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_project_status_update(
        project_id: ProjectId,
        update_id: StatusUpdateId,
        state: StatusState | None = None,
        title: str | None = None,
        body_json: dict[str, Any] | None = None,
        clear_body_json: bool = False,
        version: StatusUpdateVersion | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Edit a status update (author or admin; >=1 field); version defaults to current."""
        return do_update_project_status_update(
            runtime.get_client(),
            project_id,
            update_id,
            state,
            title,
            body_json,
            clear_body_json,
            version,
            expected_updated_at,
        )


def _register_delete_project_status_update() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_project_status_update(
        project_id: ProjectId,
        update_id: StatusUpdateId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a status update and its discussion; dry_run first, then confirm."""
        return do_delete_project_status_update(
            runtime.get_client(), project_id, update_id, confirm, dry_run, plan_token
        )


def _register_add_status_update_comment() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def add_status_update_comment(
        project_id: ProjectId,
        update_id: StatusUpdateId,
        body_json: dict[str, Any],
        parent_comment_id: int | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Comment on a status update; @mentions notify project members."""
        return do_add_status_update_comment(
            runtime.get_client(),
            project_id,
            update_id,
            body_json,
            parent_comment_id,
            idempotency_key,
        )


def _register_update_status_update_comment() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_status_update_comment(
        project_id: ProjectId,
        update_id: StatusUpdateId,
        comment_id: CommentIdArg,
        body_json: dict[str, Any],
    ) -> dict[str, Any]:
        """Edit one's own status-update comment."""
        return do_update_status_update_comment(
            runtime.get_client(), project_id, update_id, comment_id, body_json
        )


def _register_delete_status_update_comment() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_status_update_comment(
        project_id: ProjectId,
        update_id: StatusUpdateId,
        comment_id: CommentIdArg,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete one's own status-update comment; dry_run first, then confirm."""
        return do_delete_status_update_comment(
            runtime.get_client(),
            project_id,
            update_id,
            comment_id,
            confirm,
            dry_run,
            plan_token,
        )


def register_writes() -> None:
    """Register every write tool in this domain (called only when writable)."""
    _register_update_project_overview()
    _register_add_project_resource()
    _register_update_project_resource()
    _register_reorder_project_resources()
    _register_delete_project_resource()
    _register_create_project_status_update()
    _register_update_project_status_update()
    _register_delete_project_status_update()
    _register_add_status_update_comment()
    _register_update_status_update_comment()
    _register_delete_status_update_comment()
