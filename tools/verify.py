"""Run every CI check locally, in CI order, stopping at the first failure.

    python tools/verify.py

Each command below is copied verbatim from the matching `run:` step in
`.github/workflows/ci.yml`; `tests/test_ci_parity.py` fails when CI gains a
step that is not mirrored here (and when this list gains one CI does not
have). Commands run as argv lists with no shell, so the script behaves
identically on Windows and Linux.

Generic argv step execution and throwaway PostgreSQL provisioning/cleanup come
from the exact-pinned ``quoin_devtools.verify`` package. This script keeps
Dispatch's ``COMMANDS`` table, Android/Windows handling, compose digest lookup,
test-database identity and environment override.

The test and real-backend E2E steps need PostgreSQL 19 (the only supported
database). When `DISPATCH_TEST_DATABASE_URL` / `DISPATCH_E2E_DATABASE_URL` is
set it is used as-is (CI passes its service container). Otherwise this script
starts a throwaway `postgres:19-alpine` container -- digest-pinned to the same
image `compose.yaml` deploys -- on a Docker-assigned loopback port, waits until
it accepts connections, runs the step against it, and always removes the
container afterwards. No Docker and no URL is a hard failure with
instructions, never a silent test skip.

Entries are `(name, command)` or `(name, cwd, command)` where `cwd` is a
path relative to the repo root (the frontend steps run in `web/` and the
dispatch-mcp steps in `mcp/dispatch-mcp/`, matching each CI job's
`working-directory`). The command string is always the last
element of the tuple, which is what the parity test extracts.

Two kinds of entries are explicit about not running locally:
* steps marked `(CI-only)` (the Android path filter, Android SDK package
  install, PostgreSQL 19 client-tool install and Playwright browser install)
  only make sense inside GitHub Actions and are skipped with a note;
* `Android check` is skipped with a loud message when no Android SDK is
  configured, and the script then exits 2 ("incomplete, not a pass") instead
  of pretending everything passed. Set `ANDROID_HOME`/`ANDROID_SDK_ROOT`
  (and a JDK 17+) to run it.

The real-backend Playwright journey (`Web E2E (real backend)`) needs its own
fresh database and mirrors the CI frontend job: it reads
`DISPATCH_E2E_DATABASE_URL` or provisions a throwaway postgres:19-alpine
container, injects the URL into the step, and removes the container afterwards.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from quoin_devtools.verify import (
    Step,
    docker_available,
    parse_steps,
    postgres_database,
    read_postgres_image,
    run_step,
)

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
    (
        "Install PostgreSQL 19 client tools (CI-only)",
        ". /etc/os-release\n"
        "sudo install -d /usr/share/postgresql-common/pgdg\n"
        "sudo curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc "
        "https://www.postgresql.org/media/keys/ACCC4CF8.asc\n"
        'echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] '
        'https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" '
        "| sudo tee /etc/apt/sources.list.d/pgdg.list\n"
        "sudo apt-get update\n"
        "sudo apt-get install -y --no-install-recommends postgresql-client-19\n"
        "pg_bin=/usr/lib/postgresql/19/bin\n"
        'test -x "$pg_bin/pg_dump"\n'
        'test -x "$pg_bin/pg_restore"\n'
        '"$pg_bin/pg_dump" --version\n'
        '"$pg_bin/pg_restore" --version\n'
        "\"$pg_bin/pg_dump\" --version | grep -E '^pg_dump \\(PostgreSQL\\) 19\\.'\n"
        "\"$pg_bin/pg_restore\" --version | grep -E '^pg_restore \\(PostgreSQL\\) 19\\.'\n"
        'echo "Using PostgreSQL 19 client tools from $pg_bin (prepended to PATH for subsequent '
        'steps)"\n'
        'echo "$pg_bin" >> "$GITHUB_PATH"',
    ),
    (
        "Test",
        "uv run coverage run --branch --source=app -m pytest -q "
        '-m "not slow" --junitxml=pytest-report.xml --durations=25',
    ),
    ("Coverage report", "uv run coverage json -o coverage.json"),
    ("Runtime budget", "uv run python tools/check_runtime_budget.py pytest-report.xml"),
    ("Diff coverage", "uv run python tools/check_diff_coverage.py coverage.json"),
    ("New-test justification", "uv run python tools/check_new_tests.py"),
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
    (
        "Install Playwright browser (CI-only)",
        "web",
        "pnpm exec playwright install --with-deps chromium",
    ),
    ("Web E2E (mocked)", "web", "pnpm run test:e2e"),
    ("Web E2E (real backend)", "web", "pnpm run test:e2e:real"),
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
    ("dispatch-client wheel contents", "clients/python", "uv run quoin-check-wheel"),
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
E2E_DATABASE_URL_ENV = "DISPATCH_E2E_DATABASE_URL"
_TEST_STEP = "Test"
_REAL_E2E_STEP = "Web E2E (real backend)"
_READY_TIMEOUT_SECONDS = 90

_NO_DATABASE_MESSAGE = (
    f"Cannot run the test suite: {TEST_DATABASE_URL_ENV} is not set and Docker "
    "is not available.\n\n"
    "Start Docker (verify.py provisions a throwaway postgres:19-alpine container), "
    f"or set {TEST_DATABASE_URL_ENV} to an empty PostgreSQL 19 database, for example:\n"
    "  postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch"
)
_E2E_NO_DATABASE_MESSAGE = (
    f"Cannot run the real-backend E2E suite: {E2E_DATABASE_URL_ENV} is not set and Docker "
    "is not available.\n\n"
    "Start Docker (verify.py provisions a throwaway postgres:19-alpine container), "
    f"or set {E2E_DATABASE_URL_ENV} to a fresh PostgreSQL 19 database whose name ends in "
    "_test, for example:\n"
    "  postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch_test"
)


def _echo(message: str) -> None:
    print(message, flush=True)


def _postgres_image() -> str:
    """The digest-pinned Postgres image this repo deploys."""
    try:
        return read_postgres_image(ROOT / "compose.yaml")
    except ValueError as error:
        raise RuntimeError("compose.yaml has no digest-pinned postgres image to reuse") from error


_DATABASE_STEPS: dict[str, tuple[str, str, str]] = {
    _TEST_STEP: (
        TEST_DATABASE_URL_ENV,
        "test suite",
        "dispatch-test-postgres",
    ),
    _REAL_E2E_STEP: (
        E2E_DATABASE_URL_ENV,
        "real-backend E2E suite",
        "dispatch-e2e-postgres",
    ),
}


@contextmanager
def _postgres_database(
    *,
    env_var: str = TEST_DATABASE_URL_ENV,
    purpose: str = "test suite",
    container_prefix: str = "dispatch-test-postgres",
) -> Iterator[str]:
    """Yield a Postgres URL, provisioning a throwaway container if needed."""
    configured = os.environ.get(env_var, "").strip()
    if not configured and not docker_available():
        if env_var == TEST_DATABASE_URL_ENV:
            raise RuntimeError(_NO_DATABASE_MESSAGE)
        raise RuntimeError(_E2E_NO_DATABASE_MESSAGE)
    # The shared helper consumes the configured URL before it validates the
    # image, so skip the compose.yaml read when an explicit URL is set.
    image = "" if configured else _postgres_image()
    with ExitStack() as stack:
        try:
            database = stack.enter_context(
                postgres_database(
                    image,
                    user="dispatch",
                    database="dispatch_test",
                    scheme="postgresql+asyncpg",
                    env_var=env_var,
                    container_prefix=container_prefix,
                    ready_timeout=_READY_TIMEOUT_SECONDS,
                    purpose=purpose,
                    example_url="postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch_test",
                    echo=_echo,
                )
            )
        except ValueError as error:
            # The shared helper validates a configured URL postgres-only.
            raise RuntimeError(str(error)) from error
        yield database.url


def _run_step(
    name: str,
    command: str,
    cwd: Path = ROOT,
    env: dict[str, str] | None = None,
) -> int:
    """Run one step with the shared argv runner, stopping at the first failure."""
    result = run_step(
        Step(name=name, command=command),
        root=cwd,
        env=env,
        echo=_echo,
    )
    return result.returncode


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
    if not os.environ.get(TEST_DATABASE_URL_ENV, "").strip() and not docker_available():
        print(_NO_DATABASE_MESSAGE, file=sys.stderr, flush=True)
        return 1

    skipped: list[str] = []
    for step in parse_steps(COMMANDS):
        name = step.name
        command = step.command
        step_cwd = ROOT / step.cwd if step.cwd else ROOT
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
        if name in _DATABASE_STEPS:
            env_var, purpose, container_prefix = _DATABASE_STEPS[name]
            try:
                with _postgres_database(
                    env_var=env_var,
                    purpose=purpose,
                    container_prefix=container_prefix,
                ) as url:
                    env = {**os.environ, env_var: url}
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
