"""ADR 0023 new-test justification gate.

    uv run python tools/check_new_tests.py [--base <rev>]

Every test added on the branch must declare:

* ``Behavior:`` -- the observable behavior it protects.
* ``Failure:`` -- the regression that would fail it.

Python tests carry these in the test's docstring; the TypeScript/Vitest and
Playwright tests require an adjacent comment block. Tautologies (``assert
True``, constant comparisons, comparing a name to itself) and tests with no
observable assertion (for example mock-call/awaited assertions) are rejected.
Snapshot-only tests remain a review rejection; this gate catches the mechanical
cases.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import suite_health

_PY_DEF_RE = re.compile(r"^\+\s*(?:async\s+)?def\s+(test_[A-Za-z0-9_]+)\s*\(")
_TS_TEST_RE = re.compile(r"^\+\s*(?:it|test)(?:\.\w+)?\s*\(")
_BEHAVIOR_RE = re.compile(r"(?im)^\s*behaviou?r\s*:\s*\S")
_FAILURE_RE = re.compile(r"(?im)^\s*failure(?:\s+mode)?\s*:\s*\S")
_TS_BEHAVIOR_RE = re.compile(r"Behaviou?r\s*:\s*\S")
_TS_FAILURE_RE = re.compile(r"Failure(?:\s+mode)?\s*:\s*\S")
_TEST_ROOTS = ("tests", "clients/python/tests", "mcp/dispatch-mcp/tests", "web/src", "web/e2e")


_MOCK_ASSERTION_ATTRS = {
    "assert_called",
    "assert_called_once",
    "assert_called_with",
    "assert_called_once_with",
    "assert_not_called",
    "assert_any_call",
    "assert_has_calls",
    "assert_awaited",
    "assert_awaited_once",
    "assert_awaited_with",
    "assert_awaited_once_with",
    "assert_not_awaited",
    "assert_any_await",
    "assert_has_awaits",
}


def _is_constant_expression(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp):
        return _is_constant_expression(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_constant_expression(node.left) and _is_constant_expression(node.right)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_constant_expression(element) for element in node.elts)
    if isinstance(node, ast.Dict):
        return all(
            (key is None or _is_constant_expression(key)) and _is_constant_expression(value)
            for key, value in zip(node.keys, node.values, strict=True)
        )
    return False


def _has_observable_assertion(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Assert):
            return True
        if isinstance(child, ast.Call):
            target = child.func
            if isinstance(target, ast.Attribute):
                # pytest.raises/warns and unittest-style self.assert* helpers;
                # mock-call/awaited assertions are not observable outcomes.
                attr = target.attr
                mock_assertion = (
                    attr in _MOCK_ASSERTION_ATTRS
                    or attr.startswith("assert_called")
                    or attr.startswith("assert_awaited")
                )
                if attr in {"raises", "warns"}:
                    return True
                if attr.startswith("assert") and not mock_assertion:
                    return True
            if isinstance(target, ast.Name) and target.id in {"pytest_raises", "pytest_warns"}:
                return True
        if isinstance(child, (ast.With, ast.AsyncWith)):
            for item in child.items:
                ctx = item.context_expr
                if (
                    isinstance(ctx, ast.Call)
                    and isinstance(ctx.func, ast.Attribute)
                    and ctx.func.attr in {"raises", "warns"}
                ):
                    return True
    return False


def python_test_errors(path: Path, source: str, added_lines: set[int]) -> list[str]:
    """Validate newly added Python test functions at *path*."""
    errors: list[str] = []
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return [f"{path}: cannot parse: {exc}"]
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test_") or node.lineno not in added_lines:
            continue
        label = f"{path}:{node.lineno}:{node.name}"
        doc = ast.get_docstring(node) or ""
        if not _BEHAVIOR_RE.search(doc) or not _FAILURE_RE.search(doc):
            errors.append(f"{label}: new test needs Behavior: and Failure: lines in its docstring")
        if not _has_observable_assertion(node):
            errors.append(
                f"{label}: new test needs an observable assertion "
                "(assert, pytest.raises/warns or unittest assert*)"
            )
        for child in ast.walk(node):
            if not isinstance(child, ast.Assert):
                continue
            if isinstance(child.test, ast.Constant) and bool(child.test.value):
                errors.append(f"{label}: tautological assertion on line {child.lineno}")
            test = child.test
            if isinstance(test, ast.Compare):
                operands = [test.left, *test.comparators]
                if all(_is_constant_expression(operand) for operand in operands):
                    errors.append(
                        f"{label}: constant comparison on line {child.lineno} "
                        "(assert observable behavior, not constants)"
                    )
                elif (
                    len(test.ops) == 1
                    and isinstance(test.ops[0], ast.Eq)
                    and len(test.comparators) == 1
                    and isinstance(test.left, ast.Name)
                    and isinstance(test.comparators[0], ast.Name)
                    and test.left.id == test.comparators[0].id
                ):
                    errors.append(f"{label}: self-comparison on line {child.lineno}")
    return errors


def ts_test_errors(path: Path, lines: list[str], added_lines: set[int]) -> list[str]:
    """Validate newly added TypeScript/JavaScript tests at *path*."""
    errors: list[str] = []
    for line_no in sorted(added_lines):
        line = lines[line_no - 1]
        if not _TS_TEST_RE.search("+" + line):
            continue
        context = "\n".join(lines[max(0, line_no - 9) : line_no - 1])
        if not _TS_BEHAVIOR_RE.search(context) or not _TS_FAILURE_RE.search(context):
            errors.append(
                f"{path}:{line_no}: new test needs an adjacent Behavior:/Failure: comment"
            )
        window = "\n".join(lines[line_no - 1 : line_no + 40])
        if "expect(" not in window:
            errors.append(f"{path}:{line_no}: new test needs an observable expect() assertion")
    return errors


def check_diff(base: str, root: Path = suite_health.ROOT) -> list[str]:
    changed = suite_health.changed_lines(suite_health.git_diff(base, *_TEST_ROOTS))
    errors: list[str] = []
    for rel, added_lines in sorted(changed.items()):
        path = root / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if rel.endswith(".py"):
            raw = suite_health.git_diff(base, rel).splitlines()
            if any(line.startswith("+") and _PY_DEF_RE.match(line) for line in raw):
                errors.extend(python_test_errors(path, text, added_lines))
        elif rel.endswith((".ts", ".tsx", ".js", ".jsx")):
            lines = text.splitlines()
            errors.extend(ts_test_errors(path, lines, added_lines))
    return errors


def main(argv: list[str]) -> int:
    explicit = None
    if "--base" in argv:
        index = argv.index("--base")
        if index + 1 >= len(argv):
            print("--base needs a revision", file=sys.stderr)
            return 1
        explicit = argv[index + 1]
    try:
        base = suite_health.resolve_base(explicit)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    if base is None:
        print("new-test justification: no base commit; skipping (initial import)")
        return 0
    errors = check_diff(base)
    for message in errors:
        print(f"FAIL: {message}", file=sys.stderr)
    if not errors:
        print(f"new-test justification: passed against {base}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
