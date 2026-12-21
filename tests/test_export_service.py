"""Project export service: CSV rendering and the router boundary ratchet."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.schemas.export import ExportTaskRead
from app.schemas.statuses import StatusSummary
from app.services.export import render_csv

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
STATUS = StatusSummary(
    id=1,
    name="Todo",
    color=None,
    position_key="a0",
    category="todo",
    wip_limit=None,
    is_default=True,
)


def task_row(**overrides: object) -> ExportTaskRead:
    values: dict[str, Any] = {
        "id": 1,
        "key": "DSP-1",
        "task_number": 1,
        "project_id": 1,
        "workspace_id": 1,
        "board_id": None,
        "parent_task_id": None,
        "title": "First task",
        "description_json": None,
        "description_text": "",
        "priority": "medium",
        "status": STATUS,
        "status_id": 1,
        "assignee_id": None,
        "creator_id": 1,
        "due_date": None,
        "start_date": None,
        "estimate": None,
        "completed_at": None,
        "position_key": "a0",
        "version": 1,
        "custom_fields": None,
        "attachment_count": 0,
        "tags": [],
        "watcher_ids": [],
        "relations": [],
        "attachments": [],
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return ExportTaskRead(**values)


def test_render_csv_bom_header_assignee_and_parent_key() -> None:
    rows = [
        task_row(assignee_id=7),
        task_row(id=2, key="DSP-2", task_number=2, parent_task_id=1, title="Child"),
    ]
    body = render_csv(rows, {7: ("Alice Smith", "alice")})
    assert body.startswith(
        "\ufeffkey,title,status,priority,assignee,due,created,updated,parent_key,"
        "assignee_username,approval_state,approval_approvers\r\n"
    )
    assert (
        "DSP-1,First task,Todo,medium,Alice Smith,,2026-01-02T03:04:05+00:00,"
        "2026-01-02T03:04:05+00:00,,alice" in body
    )
    assert (
        "DSP-2,Child,Todo,medium,,,2026-01-02T03:04:05+00:00,2026-01-02T03:04:05+00:00,DSP-1,"
        in body
    )


def test_render_csv_neutralises_formula_injection() -> None:
    rows = [task_row(title="=HYPERLINK(...)"), task_row(id=2, key="DSP-2", title="  +cmd")]
    body = render_csv(rows, {})
    assert "'=HYPERLINK" in body
    assert "'  +cmd" in body


def test_router_holds_no_export_logic() -> None:
    source = (Path(__file__).parents[1] / "app" / "api" / "export.py").read_text(encoding="utf-8")
    for token in [
        "sqlalchemy",
        "from app.models",
        "from app.schemas",
        "from app.services.tasks",
        "select(",
        "db.scalar",
        "db.scalars",
        "db.execute",
        "ExportTaskRead(",
        "ExportCommentRead(",
        "csv.DictWriter",
        "io.StringIO",
        "not_orphan_condition",
        "resolved_relation",
        "_FORMULA_PREFIXES",
        "require_project_role",
    ]:
        assert token not in source, token
    assert "from app.services.export import" in source
