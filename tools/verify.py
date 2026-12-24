"""Run every CI check locally, in CI order, stopping at the first failure.

    python tools/verify.py

Each command below is copied verbatim from the matching `run:` step in
`.github/workflows/ci.yml`; `tests/test_ci_parity.py` fails when CI gains a
step that is not mirrored here (and when this list gains one CI does not
have). Commands run as argv lists via `subprocess.run` with no shell, so
the script behaves identically on Windows and Linux.

The test step needs PostgreSQL 19 (the only supported database). When
`DISPATCH_TEST_DATABASE_URL` is set it is used as-is (CI passes its service
container). Otherwise this script starts a throwaway `postgres:19-alpine`
container -- digest-pinned to the same image `compose.yaml` deploys -- on a
Docker-assigned loopback port, waits until it accepts connections, runs the
tests against it, and always removes the container afterwards. No Docker and
no URL is a hard failure with instructions, never a silent test skip.

Entries are `(name, command)` or `(name, cwd, command)` where `cwd` is a
path relative to the repo root (the frontend steps run in `web/` and the
dispatch-mcp steps in `mcp/dispatch-mcp/`, matching each CI job's
`working-directory`). The command string is always the last
element of the tuple, which is what the parity test extracts.

Two kinds of entries are explicit about not running locally:
* steps marked `(CI-only)` (the Android path filter and SDK package install)
  only make sense inside GitHub Actions and are skipped with a note;
* `Android check` is skipped with a loud message when no Android SDK is
  configured, and the script then exits 2 ("incomplete, not a pass") instead
  of pretending everything passed. Set `ANDROID_HOME`/`ANDROID_SDK_ROOT`
  (and a JDK 17+) to run it.
"""

from __future__ import annotations

import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (CI step name, `run:` value from ci.yml, verbatim) -- frontend entries add
# a cwd element between the name and the command.
COMMANDS: list[tuple[str, ...]] = [
    ("Lockfile is current", "uv lock --check"),
    ("Install (locked)", "uv sync --frozen"),
    ("Lint", "uv run ruff check app tests tools scripts"),
    ("Format check", "uv run ruff format --check app tests tools scripts"),
    ("Type check", "uv run mypy app tests"),
    ("Import layers", "uv run lint-imports"),
    ("Test", "uv run pytest -q"),
    ("Vulnerability scan (uv audit)", "uv audit"),
    (
        "Audit dependencies",
        "uv export --frozen --no-dev --no-emit-project --format requirements-txt "
        "-o requirements.lock\n"
        "uvx pip-audit==2.10.1 --require-hashes --disable-pip -r requirements.lock",
    ),
    ("Web install (locked)", "web", "pnpm install --frozen-lockfile"),
    (
        "Generated API types are current",
        "web",
        "pnpm run check:api",
    ),
    ("Web typecheck", "web", "pnpm typecheck"),
    ("Web lint", "web", "pnpm lint"),
    ("Web test", "web", "pnpm test"),
    ("Web build", "web", "pnpm build"),
    ("Web PWA check", "web", "pnpm check:pwa"),
    ("Web bundle check", "web", "pnpm check:bundle"),
    ("Web icon check", "web", "pnpm check:icons"),
    ("Web token check", "web", "pnpm check:tokens"),
    ("Web contrast check", "web", "pnpm check:contrast"),
    ("dispatch-mcp lockfile is current", "mcp/dispatch-mcp", "uv lock --check"),
    ("dispatch-mcp install (locked)", "mcp/dispatch-mcp", "uv sync --frozen --group dev"),
    ("dispatch-mcp lint", "mcp/dispatch-mcp", "uv run ruff check ."),
    ("dispatch-mcp format check", "mcp/dispatch-mcp", "uv run ruff format --check ."),
    ("dispatch-mcp type check", "mcp/dispatch-mcp", "uv run mypy src"),
    ("dispatch-mcp test", "mcp/dispatch-mcp", "uv run pytest -q"),
    ("dispatch-client lockfile is current", "clients/python", "uv lock --check"),
    ("dispatch-client install (locked)", "clients/python", "uv sync --frozen --group dev"),
    ("dispatch-client lint", "clients/python", "uv run ruff check ."),
    ("dispatch-client format check", "clients/python", "uv run ruff format --check ."),
    ("dispatch-client type check", "clients/python", "uv run mypy src"),
    ("dispatch-client import layers", "clients/python", "uv run lint-imports"),
    (
        "dispatch-client registry check",
        "clients/python",
        "uv run python -m dispatch_client.registry --check",
    ),
    (
        "dispatch-client OpenAPI contract",
        "clients/python",
        "uv run python scripts/check_openapi_contract.py",
    ),
    ("dispatch-client test", "clients/python", "uv run pytest -q"),
    ("dispatch-client build (no sources)", "clients/python", "uv build --no-sources"),
    (
        "dispatch-client wheel contents",
        "clients/python",
        'python -c "import glob, re, sys, zipfile; '
        "wheels = glob.glob('dist/*.whl'); assert wheels, 'no wheel found in dist/'; "
        "names = [n for w in wheels for n in zipfile.ZipFile(w).namelist()]; "
        "bad = [n for n in names if re.search(r'tests/|__pycache__|[.]env|uv[.]lock', n)]; "
        "print(f'inspected {len(wheels)} wheel(s): {len(names)} entries'); "
        "sys.exit(f'forbidden wheel entries: {bad}' if bad else 0)\"",
    ),
    # Android subproject (android/): the CI job is path-filtered by the
    # `changes` job, then installs SDK packages and runs the one check.
    (
        "Android change filter (CI-only)",
        'base="${{ github.event.pull_request.base.sha || github.event.before }}"\n'
        "android=false\n"
        'if [ "${{ github.event_name }}" = "workflow_call" ]; then\n'
        "  android=false\n"
        'elif [ -z "$base" ] || [ "$base" = "0000000000000000000000000000000000000000" ]; then\n'
        "  android=true\n"
        'elif git diff --name-only "$base" "${{ github.sha }}" '
        "| grep -Eq '^(android/|contracts/openapi-v1\\.json)'; then\n"
        "  android=true\n"
        "fi\n"
        'echo "android=$android" >> "$GITHUB_OUTPUT"',
    ),
    (
        "Android SDK packages (CI-only)",
        'yes | sdkmanager "platforms;android-37.1" "build-tools;37.0.0" > /dev/null',
    ),
    ("Android check", "android", "bash scripts/check.sh"),
]

TEST_DATABASE_URL_ENV = "DISPATCH_TEST_DATABASE_URL"
_TEST_STEP = "Test"
_READY_TIMEOUT_SECONDS = 90

_POSTGRES_IMAGE = re.compile(
    r"^\s*image:\s*(postgres:[\w.-]+@sha256:[0-9a-f]{64})\s*$",
    re.MULTILINE,
)

_NO_DATABASE_MESSAGE = (
    f"Cannot run the test suite: {TEST_DATABASE_URL_ENV} is not set and Docker "
    "is not available.\n\n"
    "Start Docker (verify.py provisions a throwaway postgres:19-alpine container), "
    f"or set {TEST_DATABASE_URL_ENV} to an empty PostgreSQL 19 database, for example:\n"
    "  postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch"
)


def _docker_command() -> str | None:
    return shutil.which("docker")


def _docker_available() -> bool:
    docker = _docker_command()
    if docker is None:
        return False
    result = subprocess.run([docker, "info"], capture_output=True)
    return result.returncode == 0


def _postgres_image() -> str:
    """The digest-pinned Postgres image this repo deploys."""
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    match = _POSTGRES_IMAGE.search(compose)
    if match is None:
        raise RuntimeError("compose.yaml has no digest-pinned postgres image to reuse")
    return match.group(1)


def _mapped_port(docker: str, container: str) -> int:
    for _ in range(20):
        result = subprocess.run(
            [docker, "port", container, "5432/tcp"], capture_output=True, text=True
        )
        mapping = result.stdout.strip().splitlines()
        if result.returncode == 0 and mapping:
            # "127.0.0.1:49153" (the last colon separates the host port).
            return int(mapping[-1].rsplit(":", 1)[1])
        time.sleep(0.25)
    raise RuntimeError(f"could not determine the host port of container {container}")


def _wait_until_ready(docker: str, container: str) -> None:
    deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        ready = subprocess.run(
            [docker, "exec", container, "pg_isready", "-U", "dispatch", "-d", "dispatch_test"],
            capture_output=True,
            text=True,
        )
        if ready.returncode == 0:
            return
        state = subprocess.run(
            [docker, "inspect", "--format", "{{.State.Running}}", container],
            capture_output=True,
            text=True,
        )
        if state.stdout.strip() != "true":
            logs = subprocess.run(
                [docker, "logs", "--tail", "30", container], capture_output=True, text=True
            )
            raise RuntimeError(
                "the test database container exited before it was ready:\n"
                f"{logs.stdout}{logs.stderr}".strip()
            )
        time.sleep(0.5)
    raise RuntimeError(f"the test database did not become ready within {_READY_TIMEOUT_SECONDS}s")


@contextmanager
def _postgres_database() -> Iterator[str]:
    """Yield a Postgres URL, provisioning a throwaway container if needed."""
    configured = os.environ.get(TEST_DATABASE_URL_ENV, "").strip()
    if configured:
        print(f"==> Test database: using {TEST_DATABASE_URL_ENV} from the environment", flush=True)
        yield configured
        return

    docker = _docker_command()
    if docker is None or not _docker_available():
        raise RuntimeError(_NO_DATABASE_MESSAGE)

    image = _postgres_image()
    container = f"dispatch-test-postgres-{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(18)
    print(f"==> Test database: starting a throwaway {image}", flush=True)
    started = subprocess.run(
        [
            docker,
            "run",
            "--detach",
            "--rm",
            "--name",
            container,
            "--env",
            "POSTGRES_USER=dispatch",
            "--env",
            f"POSTGRES_PASSWORD={password}",
            "--env",
            "POSTGRES_DB=dispatch_test",
            "--publish",
            "127.0.0.1::5432",
            image,
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        raise RuntimeError(
            f"could not start the test database container:\n{started.stderr.strip()}"
        )
    try:
        port = _mapped_port(docker, container)
        _wait_until_ready(docker, container)
        print(f"==> Test database: ready on 127.0.0.1:{port}", flush=True)
        yield f"postgresql+asyncpg://dispatch:{password}@127.0.0.1:{port}/dispatch_test"
    finally:
        print(f"==> Test database: removing container {container}", flush=True)
        subprocess.run([docker, "rm", "--force", container], capture_output=True)


def _run_step(
    name: str,
    command: str,
    cwd: Path = ROOT,
    env: dict[str, str] | None = None,
) -> int:
    # Multi-line commands (the codegen freshness step regenerates, then
    # diffs) run one logical line at a time, stopping at the first failure
    # so a failing line cannot be masked by a later passing one.
    print(f"==> {name}", flush=True)
    for segment in [line.strip() for line in command.splitlines() if line.strip()]:
        argv = shlex.split(segment)
        # Resolve through PATH explicitly: on Windows the npm-global `pnpm`
        # is a `pnpm.CMD` shim that bare `CreateProcess` cannot find by
        # name, while the resolved `.CMD` path launches fine. The displayed
        # command stays verbatim.
        resolved = shutil.which(argv[0])
        if resolved is not None:
            argv[0] = resolved
        print(f"$ {segment}  (cwd={cwd})", flush=True)
        result = subprocess.run(argv, cwd=cwd, env=env)
        if result.returncode != 0:
            print(f"FAILED ({result.returncode}): {name}", file=sys.stderr, flush=True)
            return result.returncode
    return 0


def _android_sdk_available() -> bool:
    """True when ANDROID_HOME/ANDROID_SDK_ROOT or android/local.properties points at an SDK."""
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(key, "").strip()
        if value and Path(value).is_dir():
            return True
    local = ROOT / "android" / "local.properties"
    if local.is_file():
        for line in local.read_text(encoding="utf-8").splitlines():
            if line.startswith("sdk.dir="):
                return Path(line.split("=", 1)[1].strip()).is_dir()
    return False


_GIT_BASH_CANDIDATES = (
    r"C:\Program Files\Git\bin\bash.exe",
    r"C:\Program Files\Git\usr\bin\bash.exe",
)


def _android_check_command(command: str) -> str:
    """Prefer Git Bash on Windows (the `bash` on PATH may be the WSL shim)."""
    if os.name != "nt":
        return command
    for candidate in _GIT_BASH_CANDIDATES:
        if Path(candidate).is_file():
            return f'"{candidate}" scripts/check.sh'
    return "powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1"


def main() -> int:
    if not os.environ.get(TEST_DATABASE_URL_ENV, "").strip() and not _docker_available():
        print(_NO_DATABASE_MESSAGE, file=sys.stderr, flush=True)
        return 1

    skipped: list[str] = []
    for entry in COMMANDS:
        if len(entry) == 3:
            name, cwd, command = entry
            step_cwd = ROOT / cwd
        else:
            name, command = entry
            step_cwd = ROOT
        if name.endswith("(CI-only)"):
            print(f"==> {name}: skipped locally (runs in GitHub Actions only)", flush=True)
            continue
        if name == "Android check":
            if not _android_sdk_available():
                print(
                    "SKIPPED: Android SDK not installed - the Android checks did NOT run "
                    "(set ANDROID_HOME or ANDROID_SDK_ROOT).",
                    file=sys.stderr,
                    flush=True,
                )
                skipped.append(name)
                continue
            command = _android_check_command(command)
        if name == _TEST_STEP:
            try:
                with _postgres_database() as url:
                    env = {**os.environ, TEST_DATABASE_URL_ENV: url}
                    code = _run_step(name, command, cwd=step_cwd, env=env)
            except RuntimeError as error:
                print(f"FAILED: {error}", file=sys.stderr, flush=True)
                return 1
        else:
            code = _run_step(name, command, cwd=step_cwd)
        if code != 0:
            return code
    if skipped:
        print(
            f"Incomplete, NOT a pass: {len(skipped)} check(s) skipped: {', '.join(skipped)}. "
            "Install the missing tooling to run them.",
            file=sys.stderr,
            flush=True,
        )
        return 2
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
