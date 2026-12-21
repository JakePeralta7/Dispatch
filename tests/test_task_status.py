"""Invariants for the single task status transition path."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.models import Task, TaskStatus
from app.services.task_status import (
    apply_status_transition,
    completed_at_for_transition,
    stamp_initial_completed_at,
)

ROOT = Path(__file__).resolve().parents[1]
TASKS_PACKAGE = ROOT / "app" / "services" / "tasks"
STAMP = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _status(status_id: int, category: str, position_key: str = "M") -> TaskStatus:
    return TaskStatus(
        id=status_id,
        project_id=1,
        name=f"Status {status_id}",
        category=category,
        position_key=position_key,
        is_default=False,
    )


def _task(status_id: int = 1, completed_at: datetime | None = None) -> Task:
    return Task(
        project_id=1,
        workspace_id=1,
        status_id=status_id,
        task_number=1,
        title="Task",
        creator_id=1,
        position_key="M",
        completed_at=completed_at,
    )


@pytest.mark.parametrize(
    ("old_category", "new_category", "current", "expected"),
    [
        ("todo", "done", None, "stamped"),
        ("doing", "done", None, "stamped"),
        ("todo", "done", STAMP, "replaced"),
        ("done", "done", STAMP, STAMP),
        ("done", "todo", STAMP, None),
        ("done", "doing", STAMP, None),
        ("todo", "todo", None, None),
        ("todo", "doing", None, None),
    ],
)
def test_completed_at_for_transition(
    old_category: str, new_category: str, current: datetime | None, expected: object
) -> None:
    result = completed_at_for_transition(old_category, new_category, current)
    if expected == "stamped":
        assert result is not None
    elif expected == "replaced":
        assert result is not None and result != STAMP
    else:
        assert result == expected


def test_apply_transition_moves_status_position_and_completion() -> None:
    task = _task(status_id=1)
    apply_status_transition(task, _status(1, "todo"), _status(2, "done"), new_position="Q")
    assert task.status_id == 2
    assert task.position_key == "Q"
    assert task.completed_at is not None


def test_apply_transition_without_position_keeps_the_key() -> None:
    task = _task(status_id=1)
    apply_status_transition(task, _status(1, "done"), _status(2, "done"))
    assert task.status_id == 2
    assert task.position_key == "M"


def test_initial_stamp_follows_the_status_category() -> None:
    task = _task()
    stamp_initial_completed_at(task, _status(1, "todo"))
    assert task.completed_at is None
    stamp_initial_completed_at(task, _status(2, "done"))
    assert task.completed_at is not None


def test_initial_stamp_keeps_a_duplicated_completion() -> None:
    task = _task()
    stamp_initial_completed_at(task, _status(1, "done"), current=STAMP)
    assert task.completed_at == STAMP


def _target_names(target: ast.expr) -> list[str]:
    if isinstance(target, ast.Attribute):
        return [ast.unparse(target)]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for element in target.elts for name in _target_names(element)]
    return []


def _completed_at_writes(source: str) -> list[str]:
    """Every direct write of completed_at, whatever the statement form.

    Covers plain/annotated/augmented attribute assignment (including tuple
    unpacking), ``completed_at=`` keywords (ORM constructor and
    ``.values()`), ``setattr(..., "completed_at", ...)`` and the
    dict form ``.values({"completed_at": ...})``.
    """
    writes: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign):
            targets: list[ast.expr] = list(node.targets)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        else:
            targets = []
        writes.extend(
            name
            for target in targets
            for name in _target_names(target)
            if name.rsplit(".", 1)[-1] == "completed_at"
        )
        if not isinstance(node, ast.Call):
            continue
        call_name = ast.unparse(node.func).rsplit(".", 1)[-1]
        writes.extend(
            f"{call_name}(completed_at=...)"
            for keyword in node.keywords
            if keyword.arg == "completed_at"
        )
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "setattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == "completed_at"
        ):
            writes.append("setattr(..., 'completed_at', ...)")
        writes.extend(
            f"{call_name}({{'completed_at': ...}})"
            for argument in node.args
            if isinstance(argument, ast.Dict)
            for key in argument.keys
            if isinstance(key, ast.Constant) and key.value == "completed_at"
        )
    return writes


def test_completed_at_has_exactly_one_owner() -> None:
    scannable = sorted(TASKS_PACKAGE.glob("*.py")) + [ROOT / "app/services/statuses.py"]
    for path in scannable:
        assert _completed_at_writes(path.read_text(encoding="utf-8")) == [], path


def test_task_status_positively_owns_the_writes() -> None:
    writes = _completed_at_writes(
        (ROOT / "app/services/task_status.py").read_text(encoding="utf-8")
    )
    assert "task.completed_at" in writes
    assert sum(write.startswith("values(completed_at=") for write in writes) == 2


def test_tasks_package_defines_no_completed_at_helper() -> None:
    for path in TASKS_PACKAGE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert "_completed_at" not in names, path


def _called_names(node: ast.AST) -> set[str]:
    return {
        call.func.id
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    }


def test_both_task_entry_points_share_the_transition() -> None:
    tree = ast.parse((TASKS_PACKAGE / "mutations.py").read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.AsyncFunctionDef)}
    for name in ("update_task", "move_task"):
        assert "_transition_with_dependencies" in _called_names(functions[name]), name


def test_the_shared_transition_applies_the_status_owner() -> None:
    tree = ast.parse((TASKS_PACKAGE / "dependencies.py").read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.AsyncFunctionDef)}
    assert "apply_status_transition" in _called_names(functions["_transition_with_dependencies"])
