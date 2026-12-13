"""Live checks against a seeded Dispatch instance. Skipped unless
DISPATCH_INTEGRATION=1.

Seed the fixture first (see ``evals/README.md``), then::

    $env:DISPATCH_URL = "http://127.0.0.1:8888"
    $env:DISPATCH_API_TOKEN = "<token>"
    $env:DISPATCH_INTEGRATION = "1"
    $env:DISPATCH_READ_ONLY = "false"
    uv run pytest -q -m integration

Read tests run in either mode. The single write round-trip test (create,
move, comment, delete on a throwaway task) only runs when
DISPATCH_READ_ONLY is explicitly false. Helpers are called directly, so
no write-tool registration happens here; ``tests/conftest.py`` resets the
runtime flags around every test, hence the explicit ``set_read_only`` in
the write test.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

import pytest

from dispatch_mcp import runtime
from dispatch_mcp.helpers import boards, comments, inbox, projects, search, statuses, tasks, user
from dispatch_mcp.helpers import workspaces as workspace_helpers
from dispatch_mcp.server import create_client, load_settings

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("DISPATCH_INTEGRATION"),
        reason="set DISPATCH_INTEGRATION=1 and seed a live Dispatch (see evals/README.md)",
    ),
]

EVAL_USERNAME = "dispatch-mcp-eval"
WORKSPACE_SLUG = "mcp-eval"
PROJECT_KEY_PREFIX = "EVAL"
SEEDED_TITLES = {"Crash on startup", "Add export endpoint", "Fix login redirect loop"}
THROWAWAY_TITLE = "Throwaway integration task"


@pytest.fixture(scope="module")
def client():
    settings = load_settings()
    handle = create_client(settings)
    runtime.set_client(handle)
    runtime.set_read_only(settings.read_only)
    runtime.set_max_rows(settings.max_rows)
    try:
        yield handle
    finally:
        runtime.set_client(None)
        handle.close()


def _assert_envelope(result: dict[str, Any]) -> None:
    assert isinstance(result["items"], list)
    assert result["returned_count"] == len(result["items"])
    assert isinstance(result["has_more"], bool)
    assert result["query_id"]


def _doc(text: str) -> dict[str, Any]:
    return {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [{"type": "text", "text": text}],
                }
            ],
        }
    }


def _workspace(client: Any) -> dict[str, Any]:
    result = workspace_helpers.do_list_workspaces(client, limit=50)
    _assert_envelope(result)
    match = next((row for row in result["items"] if row.get("slug") == WORKSPACE_SLUG), None)
    assert match is not None, f"seeded workspace {WORKSPACE_SLUG!r} not visible; run evals/seed.py"
    return match


def _project(client: Any, workspace_id: int) -> dict[str, Any]:
    result = projects.do_list_projects(client, workspace_id)
    _assert_envelope(result)
    match = next(
        (row for row in result["items"] if row.get("key_prefix") == PROJECT_KEY_PREFIX), None
    )
    assert match is not None, "seeded Eval Project not visible; run evals/seed.py"
    return match


def _status_by_name(client: Any, project_id: int, name: str) -> dict[str, Any]:
    result = statuses.do_list_statuses(client, project_id)
    match = next((row for row in result["items"] if row.get("name") == name), None)
    assert match is not None, f"seeded status {name!r} missing"
    return match


def _task_by_title(client: Any, project_id: int, title: str) -> dict[str, Any]:
    result = tasks.do_list_tasks(client, project_id)
    match = next((row for row in result["items"] if row.get("title") == title), None)
    assert match is not None, f"seeded task {title!r} missing; run evals/seed.py"
    return match


def test_current_user(client: Any) -> None:
    me = user.do_get_me(client)
    assert me["username"] == EVAL_USERNAME
    assert isinstance(me["id"], int)


def test_list_and_get_workspace(client: Any) -> None:
    workspace = _workspace(client)
    fetched = workspace_helpers.do_get_workspace(client, workspace["id"])
    assert fetched["slug"] == WORKSPACE_SLUG
    assert fetched["name"] == "MCP Eval"


def test_list_and_get_project(client: Any) -> None:
    workspace = _workspace(client)
    project = _project(client, workspace["id"])
    fetched = projects.do_get_project(client, project["id"])
    assert fetched["key_prefix"] == PROJECT_KEY_PREFIX
    assert fetched["name"] == "Eval Project"
    assert fetched["workspace_id"] == workspace["id"]


def test_boards_and_statuses(client: Any) -> None:
    project = _project(client, _workspace(client)["id"])
    board_result = boards.do_list_boards(client, project["id"])
    _assert_envelope(board_result)
    assert {row["name"] for row in board_result["items"]} == {"Board", "Roadmap"}

    status_result = statuses.do_list_statuses(client, project["id"])
    _assert_envelope(status_result)
    assert [row["name"] for row in status_result["items"]] == [
        "Todo",
        "In Progress",
        "Done",
        "Review",
    ]


def test_tags(client: Any) -> None:
    workspace = _workspace(client)
    result = tasks.do_list_tags(client, workspace["id"])
    _assert_envelope(result)
    assert {row["name"] for row in result["items"]} == {"bug", "enhancement"}


def test_list_tasks_and_get_by_key(client: Any) -> None:
    project = _project(client, _workspace(client)["id"])
    result = tasks.do_list_tasks(client, project["id"])
    _assert_envelope(result)
    assert result["returned_count"] == 3
    assert SEEDED_TITLES <= {row["title"] for row in result["items"]}

    crash = _task_by_title(client, project["id"], "Crash on startup")
    by_key = tasks.do_get_task_by_key(client, project["id"], crash["key"])
    assert by_key["id"] == crash["id"]
    assert by_key["key"] == crash["key"]
    assert by_key["title"] == "Crash on startup"


def test_get_task_and_comments(client: Any) -> None:
    project = _project(client, _workspace(client)["id"])
    crash = _task_by_title(client, project["id"], "Crash on startup")
    detail = tasks.do_get_task(client, crash["id"])
    assert detail["title"] == "Crash on startup"
    assert [tag["name"] for tag in detail["tags"]] == ["bug"]

    thread = comments.do_list_task_comments(client, crash["id"])
    _assert_envelope(thread)
    assert thread["returned_count"] == 1
    assert thread["items"][0]["body_text"] == "Confirmed on 1.2.3."


def test_search(client: Any) -> None:
    result = search.do_search(client, "export")
    _assert_envelope(result)
    assert "Add export endpoint" in {row["title"] for row in result["items"]}


def test_inbox_envelope(client: Any) -> None:
    result = inbox.do_list_inbox(client)
    _assert_envelope(result)


@pytest.mark.skipif(
    os.getenv("DISPATCH_READ_ONLY", "").strip().lower() not in {"false", "0", "no", "off"},
    reason="write round-trip requires DISPATCH_READ_ONLY=false explicitly",
)
def test_write_round_trip(client: Any) -> None:
    runtime.set_read_only(False)
    project = _project(client, _workspace(client)["id"])
    todo = _status_by_name(client, project["id"], "Todo")
    doing = _status_by_name(client, project["id"], "In Progress")
    task_id: int | None = None
    try:
        created = tasks.do_create_task(client, project["id"], THROWAWAY_TITLE, status_id=todo["id"])
        task_id = created["id"]
        assert created["key"].startswith(f"{PROJECT_KEY_PREFIX}-")

        moved = tasks.do_move_task(client, task_id, doing["id"])
        assert moved["status_id"] == doing["id"]
        assert moved["status"]["name"] == "In Progress"

        comment = comments.do_create_comment(
            client, task_id, body_json=_doc("Integration round-trip comment")
        )
        assert comment["body_text"] == "Integration round-trip comment"
        thread = comments.do_list_task_comments(client, task_id)
        assert "Integration round-trip comment" in {row["body_text"] for row in thread["items"]}

        with pytest.raises(runtime.DispatchMcpError) as excinfo:
            tasks.do_delete_task(client, task_id)
        assert excinfo.value.code == "CONFIRMATION_REQUIRED"
    finally:
        if task_id is not None:
            with contextlib.suppress(Exception):
                tasks.do_delete_task(client, task_id, confirm=True)

    remaining = tasks.do_list_tasks(client, project["id"])
    assert THROWAWAY_TITLE not in {row["title"] for row in remaining["items"]}
