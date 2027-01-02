"""Enforce the ADR 0023 diff-coverage ratchet on ``app/`` changed lines.

    uv run python tools/check_diff_coverage.py coverage.json

Requires a prior ``coverage json`` export (the CI Test step runs the suite
under ``coverage run --branch --source=app``). Only changed executable lines
in ``app/`` are measured; changed files absent from the coverage report are
treated as uncovered (fail closed).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import suite_health


def _normalize_coverage_files(files: dict[str, Any]) -> dict[str, Any]:
    """Map absolute coverage paths back to repo-relative keys."""
    root = suite_health.ROOT.resolve()
    normalized: dict[str, Any] = {}
    for path, entry in files.items():
        candidate = Path(path)
        if candidate.is_absolute():
            try:
                key = candidate.resolve().relative_to(root).as_posix()
            except ValueError:
                key = path
        else:
            key = path.removeprefix("./")
        normalized[key] = entry
    return normalized


def evaluate(
    coverage_data: dict[str, Any],
    changed: dict[str, set[int]],
    minimum: float,
) -> tuple[float | None, list[str]]:
    files = _normalize_coverage_files(coverage_data.get("files", {}))
    executable: set[tuple[str, int]] = set()
    covered: set[tuple[str, int]] = set()
    for path, lines in changed.items():
        if not path.startswith("app/"):
            continue
        entry = files.get(path)
        if entry is None:
            executable.update((path, line) for line in lines)
            continue
        excluded = set(entry.get("excluded_lines", []))
        measured = set(entry.get("executed_lines", [])) | set(entry.get("missing_lines", []))
        executed = set(entry.get("executed_lines", []))
        for line in lines:
            if line in excluded or line not in measured:
                continue
            executable.add((path, line))
            if line in executed:
                covered.add((path, line))
    errors: list[str] = []
    if not executable:
        print("diff coverage: no changed executable app/ lines")
        return None, errors
    percent = 100.0 * len(covered) / len(executable)
    print(
        f"diff coverage: {len(covered)}/{len(executable)} changed app/ lines "
        f"({percent:.1f}%, minimum {minimum:.0f}%)"
    )
    if percent < minimum:
        missing = sorted(executable - covered)
        sample = ", ".join(f"{path}:{line}" for path, line in missing[:10])
        errors.append(
            f"diff coverage {percent:.1f}% is below {minimum:.0f}%; "
            f"uncovered changed lines: {sample}"
        )
    return percent, errors


def main(argv: list[str]) -> int:
    coverage_path = Path(argv[1]) if len(argv) > 1 else suite_health.ROOT / "coverage.json"
    if not coverage_path.exists():
        print(f"missing coverage JSON: {coverage_path}", file=sys.stderr)
        return 1
    config = suite_health.load_config()
    try:
        base = suite_health.resolve_base(argv[2] if len(argv) > 2 else None)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    if base is None:
        print("diff coverage: no base commit; skipping (initial import)")
        return 0
    changed = suite_health.changed_lines(suite_health.git_diff(base, "app"))
    minimum = float(config["ratchets"]["diff_coverage_min_percent"])
    coverage_data = json.loads(coverage_path.read_text(encoding="utf-8"))
    _, errors = evaluate(coverage_data, changed, minimum)
    for message in errors:
        print(f"FAIL: {message}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
