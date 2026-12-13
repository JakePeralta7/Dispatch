"""Run every CI backend check locally, in CI order, stopping at the first failure.

    python tools/verify.py

Each command below is copied verbatim from the matching `run:` step in
`.github/workflows/ci.yml`; `tests/test_ci_parity.py` fails when CI gains a
step that is not mirrored here (and when this list gains one CI does not
have). Commands run as argv lists via `subprocess.run` with no shell, so
the script behaves identically on Windows and Linux.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (CI step name, `run:` value from ci.yml, verbatim)
COMMANDS: list[tuple[str, str]] = [
    ("Lockfile is current", "uv lock --check"),
    ("Install (locked)", "uv sync --frozen"),
    ("Lint", "uv run ruff check app tests tools"),
    ("Format check", "uv run ruff format --check app tests tools"),
    ("Type check", "uv run mypy app tests"),
    ("Test", "uv run pytest -q"),
]


def _run_step(name: str, command: str) -> int:
    argv = shlex.split(command)
    print(f"==> {name}", flush=True)
    print(f"$ {command}", flush=True)
    result = subprocess.run(argv, cwd=ROOT)
    if result.returncode != 0:
        print(f"FAILED ({result.returncode}): {name}", file=sys.stderr, flush=True)
        return result.returncode
    return 0


def main() -> int:
    for name, command in COMMANDS:
        code = _run_step(name, command)
        if code != 0:
            return code
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
