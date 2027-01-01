"""BE-06 module-surface ratchet for the `app.services.tasks` package.

This module documents and enforces the per-module size budgets and the
pinned public function surface of `app.services.tasks` after the former
single `tasks.py` module was split into section modules:

- Lower a budget in the same PR as a move.
- A raise is allowed only for an intentional feature wave, must be the
  module's actual size, and must be justified in the comment below (EAB82
  moved the heavy custom-field logic to app.services.custom_fields; the
  package total stays far below its pre-EAB87 ceiling of 2009).
- A new section module must be declared here with its own budget.
- `EXPECTED_PUBLIC_SURFACE` must stay re-exported from
  `app/services/tasks/__init__.py` so every existing import path stays
  valid.

Private helpers are deliberately not pinned: the split is free to move them.
"""

from __future__ import annotations

import ast
import inspect
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TASKS_PACKAGE = ROOT / "app" / "services" / "tasks"

# Post-split sizes. Every budget is the module's actual size, so growth fails
# until it is deliberately accounted for. The package total is the sum of the
# per-module budgets and only falls when a budget is lowered. E17 added the
# assignees section (join-table planning/apply plus the assignee subresource
# writers) on top of bulk operations, recurrence materialisation, dependencies
# and the custom-field/read splits. EAB-83 added the group_by list contract
# (one parameter and one call into app.services.task_grouping), so reads grew
# by those lines and its budget is the merged actual size. E06's assignment
# fan-out adds the durable notification hook to task create/patch, so
# mutations.py is raised to its merged actual size. EAB-95's timeline view
# reads dependency edges (blocked-by/blocks id lists plus project scoping) from
# the dependency summary, so dependencies.py and its reads.py call site are
# raised to their merged actual sizes. Mobile slice 0 adds the cross-project
# "My Tasks" read (list_my_tasks) so reads/__init__ budgets are the merged
# actual sizes.
MODULE_LINE_BUDGETS: dict[str, int] = {
    "__init__.py": 115,
    "activity.py": 96,
    "assignees.py": 461,
    "bulk.py": 695,
    "core.py": 155,
    "dependencies.py": 316,
    "idempotency.py": 340,
    "materialize.py": 346,
    "mutations.py": 553,
    "positions.py": 194,
    # EAB-103 adds the approval summary + detail wiring to the read model;
    # EAB-101 adds the batched task_time_totals call plus the additive
    # time_tracked_seconds argument to task_reads (3 lines actual).
    # Mobile slice 0 adds list_my_tasks (cross-project assigned-tasks read).
    "reads.py": 575,
    "taxonomy.py": 290,
}
# Total package ceiling: the sum of the per-module budgets, so it only falls.
LINE_BUDGET = sum(MODULE_LINE_BUDGETS.values())

EXPECTED_PUBLIC_SURFACE: dict[str, str] = {
    "add_task_assignee": "async",
    "add_watcher": "async",
    "attach_tag": "async",
    "bulk_tasks": "async",
    "create_relation": "async",
    "create_tag": "async",
    "create_task": "async",
    "create_task_idempotent": "async",
    "create_task_in_transaction": "async",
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
    "list_my_tasks": "async",
    "list_tasks": "async",
    "materialize_next_occurrence": "async",
    "move_task": "async",
    "not_orphan_condition": "sync",
    "publish_activity_row": "async",
    "remove_task_assignee": "async",
    "remove_watcher": "async",
    "resolve_task": "async",
    "resolved_relation": "sync",
    "restore_task": "async",
    "set_primary_assignee": "async",
    "update_task": "async",
}


def _public_defs(source: str) -> dict[str, str]:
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


def _module_sources() -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in TASKS_PACKAGE.glob("*.py")}


def test_every_module_is_within_its_documented_budget() -> None:
    sources = _module_sources()
    assert set(sources) == set(MODULE_LINE_BUDGETS)
    for name, budget in MODULE_LINE_BUDGETS.items():
        over = _over_budget(sources[name], budget)
        assert over == 0, (
            f"app/services/tasks/{name} is {over} line(s) over its {budget}-line budget"
        )


def test_package_is_within_the_documented_total_budget() -> None:
    total = sum(len(source.splitlines()) for source in _module_sources().values())
    assert total <= LINE_BUDGET, f"app/services/tasks is {total - LINE_BUDGET} line(s) over budget"


def test_budget_ratchet_fails_when_a_module_exceeds_its_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(MODULE_LINE_BUDGETS, "activity.py", 0)
    with pytest.raises(AssertionError, match="app/services/tasks/activity.py is .* over"):
        test_every_module_is_within_its_documented_budget()


def test_public_surface_matches_the_pinned_contract() -> None:
    import app.services.tasks as tasks_service

    assert tasks_service.__all__ == sorted(EXPECTED_PUBLIC_SURFACE)
    for name, kind in EXPECTED_PUBLIC_SURFACE.items():
        function = getattr(tasks_service, name)
        assert callable(function), name
        assert inspect.iscoroutinefunction(function) == (kind == "async"), name


def test_section_modules_define_no_unexported_public_function() -> None:
    for name, source in _module_sources().items():
        if name == "__init__.py":
            continue
        for public, kind in _public_defs(source).items():
            assert EXPECTED_PUBLIC_SURFACE.get(public) == kind, f"{name}: {public}"


def test_surface_ratchet_rejects_a_new_unlisted_public_function(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "fresh.py").write_text(
        "def _hidden():\n    pass\n\nasync def fresh():\n    pass\n", encoding="utf-8"
    )
    monkeypatch.setattr(sys.modules[__name__], "TASKS_PACKAGE", tmp_path)
    with pytest.raises(AssertionError, match="fresh.py: fresh"):
        test_section_modules_define_no_unexported_public_function()


def test_exactly_one_tasks_implementation_exists() -> None:
    assert TASKS_PACKAGE.is_dir() != (TASKS_PACKAGE.parent / "tasks.py").is_file()
    assert TASKS_PACKAGE.is_dir()
