"""Shared helpers for the ADR 0023 suite-health ratchets and baselines.

The machine-readable ratchet manifest lives in ``tests/suite_health.json``;
these helpers load it and resolve the git base used by the diff-based
coverage and new-test justification gates. Hub ADR 0023
(``docs/decisions/0023-test-suite-right-sizing.md`` in the master hub) is the
policy; ``docs/testing.md`` records Dispatch's baseline and thresholds.
"""

from __future__ import annotations

import ast
import functools
import json
import os
import re
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "tests" / "suite_health.json"
BASE_ENV = "DISPATCH_DIFF_BASE"
_ZERO_SHA = "0" * 40
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _resolves(ref: str) -> bool:
    return _git("rev-parse", "--verify", "--quiet", ref).returncode == 0


def resolve_base(explicit: str | None = None) -> str | None:
    """Resolve the comparison commit for PR-style diff gates.

    Order: explicit ``--base``/``DISPATCH_DIFF_BASE`` override, then ``HEAD~1``
    on main/master pushes, then the merge base with the configured base branch
    (``GITHUB_BASE_REF``), ``origin/main`` or ``main``, and finally ``HEAD~1``.
    An all-zero SHA from a new-ref push is treated as absent. An explicit base
    that does not resolve fails closed (raises ``ValueError``); ``None`` is
    returned only for a repository with no parent commit.
    """
    requested = (explicit or os.environ.get(BASE_ENV, "")).strip()
    if requested == _ZERO_SHA:
        requested = ""
    if requested:
        if not _resolves(requested):
            raise ValueError(f"base revision does not exist: {requested!r}")
        return requested
    branch = _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if branch in {"main", "master"}:
        return "HEAD~1" if _resolves("HEAD~1") else None
    candidates = ["origin/main", "main"]
    base_ref = os.environ.get("GITHUB_BASE_REF", "").strip()
    if base_ref:
        candidates.insert(0, f"origin/{base_ref}")
    for candidate in candidates:
        if _resolves(candidate):
            merged = _git("merge-base", candidate, "HEAD")
            if merged.returncode == 0 and merged.stdout.strip():
                return merged.stdout.strip()
    return "HEAD~1" if _resolves("HEAD~1") else None


def git_diff(base: str, *paths: str) -> str:
    args = ["diff", "--unified=0", f"{base}...HEAD"]
    if paths:
        args.extend(["--", *paths])
    result = _git(*args)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git diff failed")
    return result.stdout


def changed_lines(diff_text: str) -> dict[str, set[int]]:
    """Map repo-relative new-file paths to added/modified line numbers."""
    changed: dict[str, set[int]] = {}
    current: str | None = None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = None if target == "/dev/null" else target.removeprefix("b/")
            continue
        if current is None:
            continue
        match = _HUNK_RE.match(line)
        if not match:
            continue
        start = int(match.group(1))
        count = int(match.group(2) or "1")
        if count:
            changed.setdefault(current, set()).update(range(start, start + count))
    return changed


def _resolve_python_symbol(tree: ast.Module, symbol: str) -> ast.AST | None:
    """Resolve a pytest node path (``func`` or ``Class::method``) in *tree*."""
    parts = [part.split("[", 1)[0] for part in symbol.split("::") if part]
    if not parts:
        return None

    def search(nodes: list[ast.stmt], remaining: list[str]) -> ast.AST | None:
        if not remaining:
            return None
        for node in nodes:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if node.name != remaining[0]:
                continue
            if len(remaining) == 1:
                return node
            if isinstance(node, ast.ClassDef):
                return search(node.body, remaining[1:])
        return None

    return search(tree.body, parts)


def find_test_node(nodeid: str, root: Path = ROOT) -> ast.AST | None:
    """Return the AST function/class for a pytest node id, or None."""
    path_part, _, symbol = nodeid.partition("::")
    if not path_part or not symbol or Path(path_part).is_absolute():
        return None
    path = (root / path_part).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        return None
    if not path.is_file() or path.suffix != ".py":
        return None
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except OSError, SyntaxError:
        return None
    return _resolve_python_symbol(tree, symbol)


def test_node_exists(nodeid: str, root: Path = ROOT) -> bool:
    """Whether *nodeid* names an existing test function/method/class on disk."""
    path_part, _, symbol = nodeid.partition("::")
    if not path_part or not symbol or Path(path_part).is_absolute():
        return False
    path = (root / path_part).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        return False
    if not path.is_file():
        return False
    if path.suffix != ".py":
        return symbol in path.read_text(encoding="utf-8")
    return find_test_node(nodeid, root) is not None


def test_node_source(nodeid: str, root: Path = ROOT) -> str | None:
    """Source segment for a pytest node id's function/class, or None."""
    path_part, _, _symbol = nodeid.partition("::")
    node = find_test_node(nodeid, root)
    if node is None:
        return None
    path = root / path_part
    source = path.read_text(encoding="utf-8")
    return ast.get_source_segment(source, node)


def _has_quarantine_marker(node: ast.AST) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return False
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Attribute) and target.attr == "quarantine":
            return True
        if isinstance(target, ast.Name) and target.id == "quarantine":
            return True
    return False


def quarantine_errors(entries: list[dict[str, Any]], today: date, root: Path = ROOT) -> list[str]:
    """Validate quarantine entries: owner, reason, expiry, existing marked test."""
    errors: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        test = str(entry.get("test", "")).strip()
        owner = str(entry.get("owner", "")).strip()
        reason = str(entry.get("reason", "")).strip()
        expires = str(entry.get("expires", "")).strip()
        label = test or "<unknown>"
        if not test:
            errors.append("quarantine entry is missing its test nodeid")
        elif test in seen:
            errors.append(f"{test}: duplicate quarantine entry")
        else:
            seen.add(test)
            node = find_test_node(test, root)
            if node is None and not test_node_exists(test, root):
                errors.append(f"{label}: quarantine test does not exist")
            elif node is None or not _has_quarantine_marker(node):
                errors.append(f"{label}: quarantine test lacks @pytest.mark.quarantine")
        if not owner or owner.lower() in {"unknown", "tbd", "todo", "owner"}:
            errors.append(f"{label}: quarantine needs a named owner")
        if not reason:
            errors.append(f"{label}: quarantine needs a reason")
        try:
            expiry = date.fromisoformat(expires)
        except ValueError:
            errors.append(f"{label}: expires must be an ISO date")
            continue
        if expiry < today:
            errors.append(f"{label}: quarantine expired on {expiry}")
    return errors


def openapi_operations(root: Path = ROOT) -> dict[str, tuple[str, str]]:
    """Map operationId -> (METHOD, path template) from the committed contract."""
    contract = json.loads((root / "contracts" / "openapi-v1.json").read_text(encoding="utf-8"))
    operations: dict[str, tuple[str, str]] = {}
    for path, item in contract["paths"].items():
        for method, operation in item.items():
            if method in {"get", "post", "put", "delete", "patch"}:
                operations[operation["operationId"]] = (method.upper(), path)
    return operations


def _path_template_regex(path: str) -> re.Pattern[str]:
    parts = re.split(r"(\{[^}]+\})", path)
    pattern = "".join(
        "[^/?]+" if part.startswith("{") and part.endswith("}") else re.escape(part)
        for part in parts
    )
    return re.compile(f"^{pattern}(?:\\?.*)?$")


@functools.lru_cache(maxsize=4096)
def _source_index(source: str) -> tuple[tuple[str, str, str, int], ...]:
    """Return correlated (METHOD, kind, path_value, static_chars) call evidence."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ()
    known: dict[str, tuple[str, int, str | None]] = {}
    assignments = sorted(
        (node for node in ast.walk(tree) if isinstance(node, ast.Assign)),
        key=lambda node: (node.lineno, node.col_offset),
    )

    def assign_value(value: ast.AST | None) -> tuple[str, int, str | None] | None:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return re.escape(value.value), len(value.value), value.value
        if isinstance(value, ast.JoinedStr):
            parts: list[str] = []
            static_chars = 0
            for part in value.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    parts.append(re.escape(part.value))
                    static_chars += len(part.value)
                elif (
                    isinstance(part, ast.FormattedValue)
                    and isinstance(part.value, ast.Name)
                    and part.value.id in known
                ):
                    resolved = known[part.value.id]
                    parts.append(resolved[0])
                    static_chars += resolved[1]
                else:
                    parts.append(_WILDCARD)
            return "".join(parts), static_chars, None
        return None

    for _ in range(3):
        for assignment in assignments:
            if len(assignment.targets) != 1:
                continue
            target = assignment.targets[0]
            if not isinstance(target, ast.Name):
                continue
            resolved = assign_value(assignment.value)
            if resolved is not None:
                known[target.id] = resolved

    def resolve_url(expression: ast.AST | None) -> tuple[str, str, int] | None:
        if expression is None:
            return None
        if isinstance(expression, ast.Constant) and isinstance(expression.value, str):
            return "literal", expression.value, len(expression.value)
        if isinstance(expression, ast.JoinedStr):
            resolved = assign_value(expression)
            if resolved is not None:
                return "pattern", resolved[0], resolved[1]
            return None
        if isinstance(expression, ast.Name):
            resolved = known.get(expression.id)
            if resolved is None:
                return None
            pattern, static_chars, literal = resolved
            if literal is not None:
                return "literal", literal, static_chars
            return "pattern", pattern, static_chars
        return None

    evidence: list[tuple[str, str, str, int]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        attr = node.func.attr
        if attr.lower() in {"get", "post", "put", "delete", "patch"}:
            if not node.args:
                continue
            url = resolve_url(node.args[0])
            if url is not None:
                evidence.append((attr.upper(), *url))
        elif attr == "request" and len(node.args) >= 2:
            first = node.args[0]
            if (
                isinstance(first, ast.Constant)
                and isinstance(first.value, str)
                and first.value.upper() in {"GET", "POST", "PUT", "DELETE", "PATCH"}
            ):
                url = resolve_url(node.args[1])
                if url is not None:
                    evidence.append((first.value.upper(), *url))
    return tuple(evidence)


@functools.lru_cache(maxsize=512)
def _path_template_info(path: str) -> tuple[re.Pattern[str], str]:
    parts = re.split(r"(\{[^}]+\})", path)
    pattern = "".join(
        "[^/?]+" if part.startswith("{") and part.endswith("}") else re.escape(part)
        for part in parts
    )
    return re.compile(f"^{pattern}(?:\\?.*)?$"), re.sub(r"\{[^}]+\}", "sample", path)


_WILDCARD = "[^/?#]+?"


def _pattern_matches_route(path: str, pattern: str) -> bool:
    """Whether a f-string path *pattern* can address the route *path* template."""
    pattern = pattern.split(r"\?", 1)[0]
    safe = pattern.replace(_WILDCARD, "\x00")
    route_segments = path.lstrip("/").split("/")
    candidate_segments = [
        segment.replace("\x00", _WILDCARD) for segment in safe.lstrip("/").split("/")
    ]
    if len(route_segments) != len(candidate_segments):
        return False
    for route_segment, candidate_segment in zip(route_segments, candidate_segments, strict=True):
        if route_segment.startswith("{") and route_segment.endswith("}"):
            if not candidate_segment:
                return False
            continue
        if not candidate_segment:
            return False
        try:
            if re.fullmatch(candidate_segment, route_segment) is None:
                return False
        except re.error:
            return False
    return True


def operation_covered_by_test_source(method: str, path: str, source: str) -> bool:
    """True when *source* calls HTTP *method* with a URL matching *path*."""
    route, _sample = _path_template_info(path)
    for call_method, kind, value, static_chars in _source_index(source):
        if call_method != method.upper():
            continue
        if kind == "literal" and route.match(value):
            return True
        if kind == "pattern" and static_chars >= 5 and _pattern_matches_route(path, value):
            return True
    return False


def _module_constant_source(path: Path) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines: list[str] = []
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, (ast.Constant, ast.JoinedStr))
            and (not isinstance(node.value, ast.Constant) or isinstance(node.value.value, str))
        ):
            lines.append(ast.unparse(node))
    return "\n".join(lines)


@functools.lru_cache(maxsize=4096)
def _test_evidence_source(nodeid: str, root_str: str) -> str | None:
    root = Path(root_str)
    path_part, _, _symbol = nodeid.partition("::")
    test_node = find_test_node(nodeid, root)
    if test_node is None:
        return None
    path = root / path_part
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    helpers: dict[str, ast.AST] = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not node.name.startswith("test_")
    }
    segments: list[str] = []
    seen_helpers: set[str] = set()
    queue: list[ast.AST] = [test_node]
    while queue:
        current = queue.pop()
        segment = ast.get_source_segment(text, current)
        if segment is not None:
            segments.append(segment)
        for child in ast.walk(current):
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Name)
                and child.func.id in helpers
                and child.func.id not in seen_helpers
            ):
                seen_helpers.add(child.func.id)
                queue.append(helpers[child.func.id])
    constants = _module_constant_source(path)
    if constants:
        segments.insert(0, constants)
    return "\n".join(segments)


def test_evidence_source(nodeid: str, root: Path = ROOT) -> str | None:
    """Test function source plus module constants and recursively called helpers."""
    return _test_evidence_source(nodeid, str(root.resolve()))


def operation_covered_by_test_node(nodeid: str, method: str, path: str, root: Path = ROOT) -> bool:
    """True when the named test's source shows an HTTP *method* call to *path*."""
    source = _test_evidence_source(nodeid, str(root.resolve()))
    if source is None:
        return False
    return operation_covered_by_test_source(method, path, source)
