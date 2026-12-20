"""Project export/import tools (JSON document; export list fields capped)."""

from __future__ import annotations

import json
from typing import Any

from dispatch_mcp import idempotency, runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import one, upload
from dispatch_mcp.multipart import FilePart, encode_multipart
from dispatch_mcp.schema import (
    DryRun,
    ExportDocument,
    IdempotencyKey,
    ProjectId,
    UserMap,
    WorkspaceId,
)

_IMPORT_FILENAME = "export.json"


@runtime.dispatch_errors
def do_export_project(client: DispatchClient, project_id: int) -> dict[str, Any]:
    # GET /projects/{id}/export returns one JSON document (ProjectExportRead:
    # project/statuses/boards/tasks/comments), not an Items envelope, so it
    # is returned as-is -- except the potentially large tasks/comments lists,
    # capped at MAX_ROWS with an explicit truncated=true flag when capped.
    payload = dict(one(client, "GET", f"/projects/{project_id}/export", params={"format": "json"}))
    cap = runtime.get_max_rows()
    truncated = False
    for field in ("tasks", "comments"):
        value = payload.get(field)
        if isinstance(value, list) and len(value) > cap:
            payload[field] = value[:cap]
            truncated = True
    if truncated:
        payload["truncated"] = True
    return payload


@runtime.tool(annotations=runtime.READ_ONLY, untrusted=False)
def export_project(project_id: ProjectId) -> dict[str, Any]:
    """Export one project as JSON (tasks/comments capped, truncated flag)."""
    return do_export_project(runtime.get_client(), project_id)


def _json_bytes(value: dict[str, Any]) -> bytes:
    """Serialize the export document as the multipart file part."""
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


@runtime.dispatch_errors
def do_import_project(
    client: DispatchClient,
    workspace_id: int,
    export_document: dict[str, Any],
    dry_run: bool = True,
    user_map: dict[str, str] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    # POST /projects/import is multipart/form-data: the export document is a
    # JSON file part, the options are text fields. The response is the
    # ProjectImportRead report (dry_run/valid/project/counts/warnings/errors/
    # id_map), returned as-is.
    # export_project caps tasks/comments at DISPATCH_MAX_ROWS and flags the
    # document with truncated=true: importing that would silently create a
    # partial project, so refuse it and let the caller re-export in full.
    def call() -> dict[str, Any]:
        if export_document.get("truncated") is True:
            raise runtime.DispatchMcpError(
                "INVALID_INPUT",
                "export document is truncated (tasks/comments exceeded DISPATCH_MAX_ROWS); "
                "raise DISPATCH_MAX_ROWS, re-export the project and import the full document",
            )
        fields = {
            "workspace_id": str(workspace_id),
            "dry_run": "true" if dry_run else "false",
        }
        if user_map is not None:
            fields["user_map"] = json.dumps(user_map, sort_keys=True, separators=(",", ":"))
        body = encode_multipart(
            fields,
            [
                FilePart(
                    field="file",
                    filename=_IMPORT_FILENAME,
                    content=_json_bytes(export_document),
                    content_type="application/json",
                )
            ],
        )
        return upload(client, "POST", "/projects/import", body=body)

    # The import endpoint has no Idempotency-Key, so a retried import is
    # replayed from the in-process cache (process lifetime only).
    return idempotency.run(
        "import_project",
        idempotency_key,
        {
            "workspace_id": workspace_id,
            "export_document": export_document,
            "dry_run": dry_run,
            "user_map": user_map,
        },
        call,
    )


def _register_import_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def import_project(
        workspace_id: WorkspaceId,
        export_document: ExportDocument,
        dry_run: DryRun = True,
        user_map: UserMap = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Import an exported project as a new project (dry run unless dry_run=false)."""
        return do_import_project(
            runtime.get_client(),
            workspace_id,
            export_document,
            dry_run,
            user_map,
            idempotency_key,
        )


def register_writes() -> None:
    """Register this domain's write tools (project import)."""
    _register_import_project()


__all__ = [
    "do_export_project",
    "do_import_project",
    "export_project",
    "register_writes",
]
