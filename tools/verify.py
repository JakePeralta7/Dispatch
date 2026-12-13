"""Run every CI check locally, in CI order, stopping at the first failure.

    python tools/verify.py

Each command below is copied verbatim from the matching `run:` step in
`.github/workflows/ci.yml`; `tests/test_ci_parity.py` fails when CI gains a
step that is not mirrored here (and when this list gains one CI does not
have). Commands run as argv lists via `subprocess.run` with no shell, so
the script behaves identically on Windows and Linux.

Entries are `(name, command)` or `(name, cwd, command)` where `cwd` is a
path relative to the repo root (the frontend steps run in `web/`, matching
the CI job's `working-directory`). The command string is always the last
element of the tuple, which is what the parity test extracts.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (CI step name, `run:` value from ci.yml, verbatim) — frontend entries add
# a cwd element between the name and the command.
COMMANDS: list[tuple[str, ...]] = [
    ("Lockfile is current", "uv lock --check"),
    ("Install (locked)", "uv sync --frozen"),
    ("Lint", "uv run ruff check app tests tools"),
    ("Format check", "uv run ruff format --check app tests tools"),
    ("Type check", "uv run mypy app tests"),
    ("Test", "uv run pytest -q"),
    ("Web install (locked)", "web", "pnpm install --frozen-lockfile"),
    ("Web typecheck", "web", "pnpm typecheck"),
    ("Web lint", "web", "pnpm lint"),
    ("Web test", "web", "pnpm test"),
    ("Web build", "web", "pnpm build"),
    ("Web icon check", "web", "pnpm check:icons"),
    ("Web token lint", "web", "pnpm lint:tokens"),
]


def _run_step(name: str, command: str, cwd: Path = ROOT) -> int:
    argv = shlex.split(command)
    # Resolve through PATH explicitly: on Windows the npm-global `pnpm` is a
    # `pnpm.CMD` shim that bare `CreateProcess` cannot find by name, while
    # the resolved `.CMD` path launches fine. The displayed command stays
    # verbatim.
    resolved = shutil.which(argv[0])
    if resolved is not None:
        argv[0] = resolved
    print(f"==> {name}", flush=True)
    print(f"$ {command}  (cwd={cwd})", flush=True)
    result = subprocess.run(argv, cwd=cwd)
    if result.returncode != 0:
        print(f"FAILED ({result.returncode}): {name}", file=sys.stderr, flush=True)
        return result.returncode
    return 0


def main() -> int:
    for entry in COMMANDS:
        if len(entry) == 3:
            name, cwd, command = entry
            code = _run_step(name, command, cwd=ROOT / cwd)
        else:
            name, command = entry
            code = _run_step(name, command)
        if code != 0:
            return code
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
