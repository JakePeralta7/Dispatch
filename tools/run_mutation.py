"""Run the ADR 0023 mutation-score floors on the critical modules.

    uv run python tools/run_mutation.py [--module app/auth/csrf.py]

Uses ``cosmic-ray`` (fetched through ``uvx --from cosmic-ray==8.10.0``) with
each module's focused test command from ``tests/suite_health.json``. A
focused test command must pass unmutated before its mutation score is counted;
source files are snapshotted and restored even on failure. A pure DB-free
selection may set ``"noconftest": true`` in the manifest to skip Dispatch's
heavy conftest import per mutant. The nightly workflow runs this gate, not
every PR. A floor is a minimum kill percentage reviewed periodically; raise
it as tests improve.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import suite_health

_COSMIC_RAY = ["uvx", "--from", "cosmic-ray==8.10.0", "cosmic-ray"]
_MODULE_TIMEOUT_SECONDS = 900


def _pytest_command(tests: list[str], *, noconftest: bool = False) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        *tests,
        "-p",
        "no:cacheprovider",
        "--no-header",
        "-x",
    ]
    if noconftest:
        command.append("--noconftest")
    return command


def mutation_score(outcomes: list[dict]) -> tuple[int, int, float]:
    total = len(outcomes)
    killed = sum(
        1
        for row in outcomes
        if isinstance(row.get("test_outcome"), str) and row["test_outcome"] in {"killed", "timeout"}
    )
    return killed, total, (100.0 * killed / total if total else 0.0)


def _parse_dump(output: str) -> list[dict]:
    outcomes: list[dict] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        _, result = json.loads(line)
        if isinstance(result, dict):
            outcomes.append(result)
    return outcomes


def run_module(module: str, spec: dict, root: Path = suite_health.ROOT) -> tuple[float, list[str]]:
    source_path = root / module
    original = source_path.read_bytes()
    errors: list[str] = []
    pytest_command = _pytest_command(
        list(spec["tests"]), noconftest=bool(spec.get("noconftest", False))
    )
    try:
        baseline = subprocess.run(
            pytest_command,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=_MODULE_TIMEOUT_SECONDS,
            check=False,
        )
        if baseline.returncode != 0:
            errors.append(
                f"{module}: focused tests fail before mutation (baseline): "
                f"{(baseline.stdout + baseline.stderr).strip()[-500:]}"
            )
            return 0.0, errors
        with tempfile.TemporaryDirectory(prefix="dispatch-mutation-") as tmp:
            tmp_path = Path(tmp)
            config = tmp_path / "config.toml"
            session = tmp_path / "session.sqlite"
            config.write_text(
                "[cosmic-ray]\n"
                f'module-path = "{source_path}"\n'
                "timeout = 10.0\n"
                "excluded-modules = []\n"
                f'test-command = "{shlex.join(pytest_command)}"\n\n'
                "[cosmic-ray.distributor]\n"
                'name = "local"\n',
                encoding="utf-8",
            )
            for args in (
                ["init", str(config), str(session)],
                ["exec", str(config), str(session)],
            ):
                completed = subprocess.run(
                    [*_COSMIC_RAY, *args],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=_MODULE_TIMEOUT_SECONDS,
                    check=False,
                )
                if completed.returncode != 0:
                    errors.append(
                        f"{module}: cosmic-ray {args[0]} failed: {completed.stderr.strip()[-500:]}"
                    )
                    return 0.0, errors
            dumped = subprocess.run(
                [*_COSMIC_RAY, "dump", str(session)],
                cwd=root,
                capture_output=True,
                text=True,
                check=True,
            )
    finally:
        source_path.write_bytes(original)
    killed, total, percent = mutation_score(_parse_dump(dumped.stdout))
    floor = float(spec["floor_percent"])
    print(f"mutation {module}: {killed}/{total} killed ({percent:.1f}%, floor {floor:.0f}%)")
    if total == 0:
        errors.append(f"{module}: mutation run produced no mutants")
    elif percent < floor:
        errors.append(f"{module}: mutation score {percent:.1f}% is below floor {floor:.0f}%")
    return percent, errors


def main(argv: list[str]) -> int:
    selected = None
    if "--module" in argv:
        index = argv.index("--module")
        if index + 1 >= len(argv):
            print("--module needs a path", file=sys.stderr)
            return 1
        selected = argv[index + 1]
    floors = suite_health.load_config()["mutation_floors"]
    errors: list[str] = []
    if selected and selected not in floors:
        print(f"FAIL: no mutation floor configured for {selected}", file=sys.stderr)
        return 1
    for module, spec in floors.items():
        if selected and module != selected:
            continue
        _, module_errors = run_module(module, spec)
        errors.extend(module_errors)
    for error in errors:
        print(f"FAIL: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
