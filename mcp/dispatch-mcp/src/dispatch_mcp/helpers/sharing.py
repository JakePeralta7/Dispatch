"""External-sharing tools (E19): public share links and workspace guests.

Reads are always available; writes register only outside read-only mode. Share
link creation returns the capability token exactly once (never on later
reads), and revocation/guest removal are destructive tools with a dry-run plan
and plan token. Guest grants are explicit project assignments validated by the
Dispatch API -- a guest never sees an unrelated project.
"""

from __future__ import annotations

from typing import Any

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_offset,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    ExpiresAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectGrants,
    ProjectId,
    ShareLinkId,
    SharePassword,
    ShareScope,
    UserId,
    WorkspaceId,
)

# --- reads -------------------------------------------------------------------


@runtime.dispatch_errors
def do_list_share_links(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    return paged_offset(
        client, "GET", f"/projects/{project_id}/share-links", page=page, limit=limit
    )


@runtime.dispatch_errors
def do_get_share_link(
    client: DispatchClient, project_id: int, share_link_id: int
) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}/share-links/{share_link_id}")


@runtime.dispatch_errors
def do_list_guests(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    return paged_offset(client, "GET", f"/workspaces/{workspace_id}/guests", page=page, limit=limit)


@runtime.dispatch_errors
def do_get_guest(client: DispatchClient, workspace_id: int, user_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}/guests/{user_id}")


@runtime.tool(annotations=runtime.READ_ONLY)
def list_share_links(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List a project's public share links (metadata only). Not guests; use list_guests."""
    return do_list_share_links(runtime.get_client(), project_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_share_link(
    project_id: ProjectId,
    share_link_id: ShareLinkId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one share link's metadata. The token is only returned at creation."""
    return do_get_share_link(runtime.get_client(), project_id, share_link_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_guests(
    workspace_id: WorkspaceId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace guests and their project grants. Not workspace members."""
    return do_list_guests(runtime.get_client(), workspace_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_guest(
    workspace_id: WorkspaceId,
    user_id: UserId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one workspace guest with project grants. Not a workspace member read."""
    return do_get_guest(runtime.get_client(), workspace_id, user_id)


# --- writes ------------------------------------------------------------------


@runtime.dispatch_errors
def do_create_share_link(
    client: DispatchClient,
    project_id: int,
    scope: str,
    board_id: int | None = None,
    task_id: int | None = None,
    label: str | None = None,
    expires_at: str | None = None,
    password: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"scope": scope}
        if board_id is not None:
            body["board_id"] = board_id
        if task_id is not None:
            body["task_id"] = task_id
        if label is not None:
            body["label"] = label
        if expires_at is not None:
            body["expires_at"] = expires_at
        if password is not None:
            body["password"] = password
        return write(client, "POST", f"/projects/{project_id}/share-links", json=body)

    # The password is deliberately not part of the replay fingerprint: it is a
    # secret and the cache lives in memory. Same key + same target replays.
    return idempotency.run(
        "create_share_link",
        idempotency_key,
        {
            "project_id": project_id,
            "scope": scope,
            "board_id": board_id,
            "task_id": task_id,
            "label": label,
            "expires_at": expires_at,
        },
        call,
    )


def _revoke_share_link_plan(
    client: DispatchClient, project_id: int, share_link_id: int
) -> safety.Plan:
    link = one(client, "GET", f"/projects/{project_id}/share-links/{share_link_id}")
    target = {
        key: link[key]
        for key in ("id", "scope", "board_id", "task_id", "label", "token_prefix", "expires_at")
        if link.get(key) is not None
    }
    return safety.Plan(
        tool="revoke_share_link",
        action="revoke public share link",
        arguments={"project_id": project_id, "share_link_id": share_link_id},
        target=target,
        note="The link becomes a uniform 404; the row is kept for audit history.",
    )


@runtime.dispatch_errors
def do_revoke_share_link(
    client: DispatchClient,
    project_id: int,
    share_link_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "revoke_share_link",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _revoke_share_link_plan(client, project_id, share_link_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/share-links/{share_link_id}")


@runtime.dispatch_errors
def do_invite_guest(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    project_grants: list[dict[str, Any]] | None = None,
    send_invitation: bool = False,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {
            "user_id": user_id,
            "project_grants": project_grants or [],
            "send_invitation": send_invitation,
        }
        return write(client, "POST", f"/workspaces/{workspace_id}/guests", json=body)

    return idempotency.run(
        "invite_guest",
        idempotency_key,
        {
            "workspace_id": workspace_id,
            "user_id": user_id,
            "project_grants": project_grants,
            "send_invitation": send_invitation,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_guest(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    project_grants: list[dict[str, Any]],
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    if expected_updated_at is not None:
        check_updated_at(
            one(client, "GET", f"/workspaces/{workspace_id}/guests/{user_id}"),
            expected_updated_at,
            "guest",
        )
    return write(
        client,
        "PATCH",
        f"/workspaces/{workspace_id}/guests/{user_id}",
        json={"project_grants": project_grants},
    )


def _revoke_guest_plan(client: DispatchClient, workspace_id: int, user_id: int) -> safety.Plan:
    guest = one(client, "GET", f"/workspaces/{workspace_id}/guests/{user_id}")
    target = {
        "workspace_id": workspace_id,
        "user_id": user_id,
        "username": guest.get("username"),
        "project_count": len(guest.get("project_grants") or []),
    }
    return safety.Plan(
        tool="revoke_guest",
        action="remove workspace guest",
        arguments={"workspace_id": workspace_id, "user_id": user_id},
        target={key: value for key, value in target.items() if value is not None},
        affected_count=1 + len(guest.get("project_grants") or []),
        note="Removes the guest membership and every project grant; the user account stays.",
    )


@runtime.dispatch_errors
def do_revoke_guest(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "revoke_guest",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _revoke_guest_plan(client, workspace_id, user_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}/guests/{user_id}")


def _register_create_share_link() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_share_link(
        project_id: ProjectId,
        scope: ShareScope,
        board_id: int | None = None,
        task_id: int | None = None,
        label: str | None = None,
        expires_at: ExpiresAt = None,
        password: SharePassword = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a read-only public link for a project/board/task; token returned once."""
        return do_create_share_link(
            runtime.get_client(),
            project_id,
            scope,
            board_id,
            task_id,
            label,
            expires_at,
            password,
            idempotency_key,
        )


def _register_revoke_share_link() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def revoke_share_link(
        project_id: ProjectId,
        share_link_id: ShareLinkId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Revoke a public link; dry_run previews, confirm=true applies."""
        return do_revoke_share_link(
            runtime.get_client(), project_id, share_link_id, confirm, dry_run, plan_token
        )


def _register_invite_guest() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def invite_guest(
        workspace_id: WorkspaceId,
        user_id: UserId,
        project_grants: ProjectGrants = None,
        send_invitation: bool = False,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Invite an existing user as a workspace guest with explicit project grants."""
        return do_invite_guest(
            runtime.get_client(),
            workspace_id,
            user_id,
            project_grants,
            send_invitation,
            idempotency_key,
        )


def _register_update_guest() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_guest(
        workspace_id: WorkspaceId,
        user_id: UserId,
        project_grants: ProjectGrants,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Replace a guest's project grants (the full desired set)."""
        if project_grants is None:
            raise runtime.DispatchMcpError(
                "INVALID_INPUT", "project_grants is required (send [] to remove every grant)"
            )
        return do_update_guest(
            runtime.get_client(), workspace_id, user_id, project_grants, expected_updated_at
        )


def _register_revoke_guest() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def revoke_guest(
        workspace_id: WorkspaceId,
        user_id: UserId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Remove a guest and every grant; dry_run previews, confirm=true applies."""
        return do_revoke_guest(
            runtime.get_client(), workspace_id, user_id, confirm, dry_run, plan_token
        )


_WRITE_REGISTRARS = (
    _register_create_share_link,
    _register_revoke_share_link,
    _register_invite_guest,
    _register_update_guest,
    _register_revoke_guest,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_create_share_link",
    "do_get_guest",
    "do_get_share_link",
    "do_invite_guest",
    "do_list_guests",
    "do_list_share_links",
    "do_revoke_guest",
    "do_revoke_share_link",
    "do_update_guest",
    "get_guest",
    "get_share_link",
    "list_guests",
    "list_share_links",
    "register_writes",
]
