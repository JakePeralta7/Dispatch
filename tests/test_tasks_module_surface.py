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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS_PACKAGE = ROOT / "app" / "services" / "tasks"

# Post-split sizes. Every budget is the module's actual size, so growth fails
# until it is deliberately accounted for. EAB82 moved the custom-field
# planning out of mutations into app.services.custom_fields; reads keeps only
# one query object param, the batched value read and one helper call. The
# package total (1997) is still below the pre-EAB87 ceiling (2009).
MODULE_LINE_BUDGETS: dict[str, int] = {
    "__init__.py": 104,
    "activity.py": 95,
    "bulk.py": 634,
    "core.py": 155,
    # EAB94 adds the finish-to-start dependency engine as its own section
    # module (summaries, cycle prevention, policy enforcement, unblock events).
    "dependencies.py": 282,
    "idempotency.py": 304,
    "materialize.py": 302,
    # EAB94 grows mutations with milestone validation, blocked-transition
    # dispatch and unblock notices, reads with the batched dependency summary
    # and taxonomy with cycle prevention, relation locks and unblock-on-removal;
    # the dependency engine owns the shared transition helper.
    "mutations.py": 507,
    "positions.py": 194,
    "reads.py": 457,
    "taxonomy.py": 290,
}
# Total package ceiling: the sum of the per-module budgets, so it only falls.
LINE_BUDGET = sum(MODULE_LINE_BUDGETS.values())

EXPECTED_PUBLIC_SURFACE: dict[str, str] = {
    "add_watcher": "async",
    "attach_tag": "async",
    "bulk_tasks": "async",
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
    "materialize_next_occurrence": "async",
    "move_task": "async",
    "not_orphan_condition": "sync",
    "publish_activity_row": "async",
    "remove_watcher": "async",
    "resolve_task": "async",
    "resolved_relation": "sync",
    "restore_task": "async",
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


def test_budget_helper_reports_growth() -> None:
    assert _over_budget("one\ntwo\nthree\n", 2) == 1
    assert _over_budget("one\ntwo\nthree\n", 3) == 0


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


def test_surface_helper_flags_a_new_public_function() -> None:
    source = "def _hidden():\n    pass\n\ndef fresh():\n    pass\n"
    assert _public_defs(source) == {"fresh": "sync"}
    assert _public_defs("async def fresh():\n    pass\n") == {"fresh": "async"}


def test_exactly_one_tasks_implementation_exists() -> None:
    assert TASKS_PACKAGE.is_dir() != (TASKS_PACKAGE.parent / "tasks.py").is_file()
    assert TASKS_PACKAGE.is_dir()
