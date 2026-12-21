"""Project export/import tools (JSON document; export list fields capped)."""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from typing import Any

import anyio
from mcp.server.mcpserver.context import Context

from dispatch_mcp import idempotency, runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import one, paged_all, upload
from dispatch_mcp.multipart import FilePart, encode_multipart
from dispatch_mcp.schema import (
    ColumnMap,
    DryRun,
    ExportDocument,
    IdempotencyKey,
    ImportSource,
    ProjectId,
    UserMap,
    WorkspaceId,
)

_IMPORT_FILENAME = "export.json"


async def _run_in_worker(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run one blocking helper off the event loop.

    The HTTP client is synchronous, so the tool coroutine keeps the event loop
    free by delegating the actual call to an anyio worker thread. Contextvars
    (the correlation ID) are copied into the worker.
    """
    return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))


async def _bridge_progress(ctx: Context, done: int, total: int, text: str) -> bool:
    """Report progress from the event loop; False means the client cancelled."""
    await runtime.report_progress(ctx, done, total, runtime.progress_message(text))
    return not runtime.cancellation_requested(ctx)


def _thread_progress(
    ctx: Context,
    done: int,
    total: int,
    text: str,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> bool:
    """Report progress from inside a worker thread (best-effort).

    Returns False when the client has cancelled so a multi-step export can
    stop between projects. Any progress failure keeps the export going.
    """
    if cancelled is not None and cancelled():
        return False
    try:
        # Raises the backend cancellation exception if the host task's cancel
        # scope is already cancelled (the SDK interrupts the request on
        # notifications/cancelled).
        anyio.from_thread.check_cancelled()
    except RuntimeError:
        pass  # not an anyio worker thread (direct helper calls in tests)
    except BaseException:  # noqa: BLE001 - cancelled: stop before the next project
        return False
    if runtime.cancellation_requested(ctx):
        return False
    try:
        return anyio.from_thread.run(_bridge_progress, ctx, done, total, text)
    except Exception:  # progress must never fail the export
        runtime.logger.debug("progress bridge failed", exc_info=True)
        return not runtime.cancellation_requested(ctx)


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
async def export_project(project_id: ProjectId, ctx: Context) -> dict[str, Any]:
    """Export one project JSON archive (capped, truncated flag). Not a whole workspace."""
    await runtime.report_progress(
        ctx, 0, 1, runtime.progress_message("export_project: reading project archive")
    )
    result = await _run_in_worker(do_export_project, runtime.get_client(), project_id)
    await runtime.report_progress(ctx, 1, 1, runtime.progress_message("export_project: complete"))
    return result


@runtime.dispatch_errors
def do_export_workspace(
    client: DispatchClient,
    workspace_id: int,
    *,
    on_progress: Callable[[int, int, str], bool] | None = None,
) -> dict[str, Any]:
    # The workspace NDJSON stream is not a JSON body the shared client can
    # validate, so the MCP composes the same data from the project-export
    # endpoint. The REST workspace export requires workspace admin+, so this
    # tool checks the same role first, then exports every listed project and
    # skips (reports) projects where the caller only has viewer access.
    workspace = one(client, "GET", f"/workspaces/{workspace_id}")
    if workspace.get("role") not in {"owner", "admin"}:
        raise runtime.DispatchMcpError(
            "FORBIDDEN",
            "export_workspace requires the owner or admin role in the workspace",
        )
    cap = runtime.get_max_rows()
    listing = paged_all(client, "GET", f"/workspaces/{workspace_id}/projects", page=1, limit=cap)
    projects: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    remaining = cap
    truncated = bool(listing["has_more"])
    total_projects = len(listing["items"])
    for index, row in enumerate(listing["items"], start=1):
        if on_progress is not None and not on_progress(
            index - 1, total_projects, f"export_workspace: project {index}/{total_projects}"
        ):
            # The client cancelled: stop between projects. The request itself
            # is interrupted by the SDK (no response is sent after
            # notifications/cancelled), so this partial result normally never
            # reaches the client; truncated stays honest for a client that
            # only sets the cancel event.
            truncated = True
            break
        project_id = row.get("id")
        if not isinstance(project_id, int) or isinstance(project_id, bool):
            continue
        if remaining <= 0:
            truncated = True
            break
        try:
            archive = do_export_project(client, project_id)
        except runtime.DispatchMcpError as exc:
            if exc.code not in {"FORBIDDEN", "NOT_FOUND"}:
                raise
            skipped.append({"project_id": project_id, "code": exc.code, "message": exc.message})
            continue
        tasks = archive.get("tasks")
        comments = archive.get("comments")
        task_rows = tasks if isinstance(tasks, list) else []
        comment_rows = comments if isinstance(comments, list) else []
        if len(task_rows) + len(comment_rows) > remaining:
            kept_tasks = task_rows[:remaining]
            kept_comments = comment_rows[: max(0, remaining - len(kept_tasks))]
            archive["tasks"] = kept_tasks
            archive["comments"] = kept_comments
            archive["truncated"] = True
            truncated = True
        remaining -= len(archive.get("tasks") or []) + len(archive.get("comments") or [])
        projects.append(archive)
    return {
        "workspace_id": workspace_id,
        "projects": projects,
        "skipped": skipped,
        "truncated": truncated,
        "query_id": runtime.current_query_id(),
    }


@runtime.tool(annotations=runtime.READ_ONLY, untrusted=False)
async def export_workspace(workspace_id: WorkspaceId, ctx: Context) -> dict[str, Any]:
    """Export workspace projects as JSON archives. Not one project; use export_project."""

    cancelled = runtime.cancellation_probe()

    def on_progress(done: int, total: int, text: str) -> bool:
        return _thread_progress(ctx, done, total, text, cancelled=cancelled)

    return await _run_in_worker(
        do_export_workspace,
        runtime.get_client(),
        workspace_id,
        on_progress=on_progress,
    )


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
    async def import_project(
        workspace_id: WorkspaceId,
        export_document: ExportDocument,
        dry_run: DryRun = True,
        user_map: UserMap = None,
        idempotency_key: IdempotencyKey = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Import project export JSON (dry run unless dry_run=false). Not CSV; see import_tasks."""
        await runtime.report_progress(
            ctx,
            0,
            1,
            runtime.progress_message(f"import_project: starting (dry_run={dry_run})"),
        )
        result = await _run_in_worker(
            do_import_project,
            runtime.get_client(),
            workspace_id,
            export_document,
            dry_run,
            user_map,
            idempotency_key,
        )
        await runtime.report_progress(
            ctx, 1, 1, runtime.progress_message("import_project: complete")
        )
        return result


def _source_file(file_text: str, source: str) -> tuple[str, bytes, str]:
    """Multipart file name/content type for a text-based source export."""
    if source == "trello":
        return "import.json", file_text.encode("utf-8"), "application/json"
    return "import.csv", file_text.encode("utf-8"), "text/csv"


def _default_project_name(source: str) -> str:
    """A useful project name when the caller did not pass one.

    Without this the server derives the name from the multipart filename
    ("import.csv"), which would create a project literally called "import".
    """
    labels = {
        "asana": "Asana import",
        "monday": "Monday import",
        "trello": "Trello import",
        "jira": "Jira import",
        "csv": "CSV import",
    }
    return labels.get(source, "Imported tasks")


@runtime.dispatch_errors
def do_import_tasks(
    client: DispatchClient,
    workspace_id: int,
    file_text: str,
    *,
    source: str = "auto",
    column_map: dict[str, Any] | None = None,
    project_name: str | None = None,
    dry_run: bool = True,
    user_map: dict[str, str] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    # Text sources only: a CSV/JSON export is pasted as text (XLSX binaries
    # stay on the REST/web surface). The server parses and validates it with
    # the same archive pipeline as import_project.
    def call() -> dict[str, Any]:
        if not file_text.strip():
            raise runtime.DispatchMcpError(
                "INVALID_INPUT", "file_text is empty; paste the CSV or JSON export"
            )
        if source == "auto" and project_name is not None and project_name.strip():
            # auto may resolve to a Dispatch archive, where project_name is an
            # invalid option; require an explicit source when naming the project.
            raise runtime.DispatchMcpError(
                "INVALID_INPUT", "project_name requires an explicit source (not auto)"
            )
        filename, payload, content_type = _source_file(file_text, source)
        fields = {
            "workspace_id": str(workspace_id),
            "dry_run": "true" if dry_run else "false",
            "source": source,
        }
        if source != "auto":
            fields["project_name"] = (project_name or "").strip() or _default_project_name(source)
        if column_map is not None:
            fields["column_map"] = json.dumps(column_map, sort_keys=True, separators=(",", ":"))
        if user_map is not None:
            fields["user_map"] = json.dumps(user_map, sort_keys=True, separators=(",", ":"))
        body = encode_multipart(
            fields,
            [
                FilePart(
                    field="file",
                    filename=filename,
                    content=payload,
                    content_type=content_type,
                )
            ],
        )
        return upload(client, "POST", "/projects/import", body=body)

    # POST /projects/import has no Idempotency-Key of its own: retries are
    # replayed from the in-process cache, like import_project.
    return idempotency.run(
        "import_tasks",
        idempotency_key,
        {
            "workspace_id": workspace_id,
            "file_text": file_text,
            "source": source,
            "column_map": column_map,
            "project_name": project_name,
            "dry_run": dry_run,
            "user_map": user_map,
        },
        call,
    )


def _register_import_tasks() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    async def import_tasks(
        workspace_id: WorkspaceId,
        file_text: str,
        source: ImportSource = "auto",
        column_map: ColumnMap = None,
        project_name: str | None = None,
        dry_run: DryRun = True,
        user_map: UserMap = None,
        idempotency_key: IdempotencyKey = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Import CSV/JSON task text (dry run unless dry_run=false). Not project archive."""
        await runtime.report_progress(
            ctx,
            0,
            1,
            runtime.progress_message(
                f"import_tasks: starting (source={source}, dry_run={dry_run})"
            ),
        )
        result = await _run_in_worker(
            do_import_tasks,
            runtime.get_client(),
            workspace_id,
            file_text,
            source=source,
            column_map=column_map,
            project_name=project_name,
            dry_run=dry_run,
            user_map=user_map,
            idempotency_key=idempotency_key,
        )
        await runtime.report_progress(ctx, 1, 1, runtime.progress_message("import_tasks: complete"))
        return result


def register_writes() -> None:
    """Register this domain's write tools (project and task import)."""
    _register_import_project()
    _register_import_tasks()


__all__ = [
    "do_export_project",
    "do_export_workspace",
    "do_import_project",
    "do_import_tasks",
    "export_project",
    "export_workspace",
    "register_writes",
]
