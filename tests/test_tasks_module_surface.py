"""BE-06 pre-split ratchet for `app/services/tasks.py`.

This module documents and enforces the module size budget and the pinned
public function surface of `app/services/tasks.py` while it is still a
single module. It is a characterization ratchet, not a behavior test:

- Lower `LINE_BUDGET` in the same PR as each split move; never raise it.
- The split PR replaces the file assertion with the package assertion and
  must keep `EXPECTED_PUBLIC_SURFACE` re-exported from
  `app/services/tasks/__init__.py` so every existing import path stays
  valid.

Private helpers are deliberately not pinned: the split is free to move them.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS_PATH = ROOT / "app" / "services" / "tasks.py"
LINE_BUDGET = 1773  # size on main when the ratchet landed; only lower it

EXPECTED_PUBLIC_SURFACE: dict[str, str] = {
    "add_watcher": "async",
    "attach_tag": "async",
    "create_relation": "async",
    "create_tag": "async",
    "create_task": "async",
    "create_task_idempotent": "async",
    "delete_relation": "async",
    "delete_task": "async",
    "detach_tag": "async",
    "duplicate_task": "async",
    "get_board_columns": "async",
    "get_task": "async",
    "get_task_by_key": "async",
    "list_project_activity": "async",
    "list_tags": "async",
    "list_task_activity": "async",
    "list_tasks": "async",
    "move_task": "async",
    "not_orphan_condition": "sync",
    "publish_activity_row": "async",
    "remove_watcher": "async",
    "resolve_task": "async",
    "resolved_relation": "sync",
    "restore_task": "async",
    "update_task": "async",
}


def _top_level_defs(source: str) -> dict[str, str]:
    """Public top-level function name -> "sync"/"async" from one source string."""
    surface: dict[str, str] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.AsyncFunctionDef):
            surface[node.name] = "async"
        elif isinstance(node, ast.FunctionDef):
            surface[node.name] = "sync"
    return {name: kind for name, kind in surface.items() if not name.startswith("_")}


def _over_budget(source: str, budget: int) -> int:
    """Lines over the budget (0 when within it)."""
    return max(0, len(source.splitlines()) - budget)


def test_tasks_module_is_within_the_documented_budget() -> None:
    over = _over_budget(TASKS_PATH.read_text(encoding="utf-8"), LINE_BUDGET)
    assert over == 0, f"app/services/tasks.py is {over} line(s) over its {LINE_BUDGET}-line budget"


def test_budget_helper_reports_growth() -> None:
    assert _over_budget("one\ntwo\nthree\n", 2) == 1
    assert _over_budget("one\ntwo\nthree\n", 3) == 0


def test_public_surface_matches_the_pinned_contract() -> None:
    assert _top_level_defs(TASKS_PATH.read_text(encoding="utf-8")) == EXPECTED_PUBLIC_SURFACE


def test_surface_helper_flags_a_new_public_function() -> None:
    source = "def _hidden():\n    pass\n\ndef fresh():\n    pass\n"
    assert _top_level_defs(source) == {"fresh": "sync"}
    assert _top_level_defs("async def fresh():\n    pass\n") == {"fresh": "async"}


def test_every_pinned_name_is_importable_from_the_module() -> None:
    import app.services.tasks as tasks_service

    for name, kind in EXPECTED_PUBLIC_SURFACE.items():
        function = getattr(tasks_service, name)
        assert callable(function), name
        assert inspect.iscoroutinefunction(function) == (kind == "async"), name


def test_exactly_one_tasks_implementation_exists() -> None:
    assert TASKS_PATH.is_file() != (TASKS_PATH.parent / "tasks").is_dir()
