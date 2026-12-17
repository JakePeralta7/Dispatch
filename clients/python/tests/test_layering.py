"""The package never imports the Dispatch server or its web framework."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "dispatch_client"

FORBIDDEN_ROOTS = frozenset({"app", "dispatch_mcp", "fastapi", "starlette", "sqlalchemy", "celery"})


def _python_files() -> list[Path]:
    return sorted(PACKAGE.rglob("*.py"))


def _imported_roots(tree: ast.AST) -> Iterator[tuple[str, int]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0], node.lineno
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module.split(".")[0], node.lineno


def test_no_forbidden_imports() -> None:
    violations: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for root, lineno in _imported_roots(tree):
            if root in FORBIDDEN_ROOTS:
                violations.append(f"{path.relative_to(PACKAGE)}:{lineno} imports {root}")
    assert violations == []


def test_models_import_nothing_from_the_rest_of_the_client() -> None:
    violations: list[str] = []
    for path in sorted((PACKAGE / "models").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            relative = path.relative_to(PACKAGE)
            if node.level >= 2:
                violations.append(f"{relative}:{node.lineno} imports above the models package")
            elif (
                node.level == 0
                and node.module
                and node.module.startswith("dispatch_client")
                and not node.module.startswith("dispatch_client.models")
            ):
                violations.append(f"{relative}:{node.lineno} imports {node.module}")
    assert violations == []
