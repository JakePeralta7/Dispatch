"""Shared helpers for the ADR 0023 suite-health ratchets and baselines.

The machine-readable ratchet manifest lives in ``tests/suite_health.json``;
these helpers load it and resolve the git base used by the diff-based
coverage and new-test justification gates. Hub ADR 0023
(``docs/decisions/0023-test-suite-right-sizing.md`` in the master hub) is the
policy; ``docs/testing.md`` records Dispatch's baseline and thresholds.
"""

from __future__ import annotations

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


def quarantine_errors(entries: list[dict[str, Any]], today: date) -> list[str]:
    """Validate quarantine entries: each has an owner, reason and unexpired date."""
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
        seen.add(test)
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
