"""Adoption contract for shared `quoin-devtools` dev/CI tooling.

Dispatch keeps host-owned configuration (migration exemption registry and
repo-root-anchored paths, verify COMMANDS table, test fixtures/table list and
Android/Windows host tests); the generic AST lint rules, CLI, workflow parsing
and parity comparison, test-database URL/guard helpers, truncate SQL builder
and identifier quoting come from the exact-pinned package.
"""

from __future__ import annotations

import contextlib
import importlib.util
import subprocess
import sys
import textwrap
import tomllib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from quoin_devtools import migration_lint as shared_migration_lint
from quoin_devtools import pytest_helpers as shared_pytest_helpers
from quoin_devtools import testing as shared_testing
from quoin_devtools import verify as shared_verify

import scripts.migration_lint as dispatch_migration_lint

ROOT = Path(__file__).resolve().parents[1]
MIGRATION_LINT_SCRIPT = ROOT / "scripts" / "migration_lint.py"
CI_PARITY_TEST = ROOT / "tests" / "test_ci_parity.py"
VERIFY_SCRIPT = ROOT / "tools" / "verify.py"
OPENAPI_ENTRYPOINT = ROOT / "app" / "__main__.py"
OPENAPI_FRESHNESS_TEST = ROOT / "tests" / "test_openapi_freshness.py"
CLIENT_DIR = ROOT / "clients" / "python"
CLIENT_GENERATE_SCRIPT = CLIENT_DIR / "scripts" / "generate_models.py"
CLIENT_CONTRACT_SCRIPT = CLIENT_DIR / "scripts" / "check_openapi_contract.py"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
PUBLISH_CLIENT_WORKFLOW = ROOT / ".github" / "workflows" / "publish-dispatch-client.yml"
CONFTEST = ROOT / "tests" / "conftest.py"
DB_GUARD_TEST = ROOT / "tests" / "test_db_guard.py"
BACKUP_TEST = ROOT / "tests" / "test_backup.py"


def _load_verify() -> ModuleType:
    spec = importlib.util.spec_from_file_location("dispatch_verify_adoption", VERIFY_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_quoin_devtools_dev_pin_and_pypi_lock() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev_dependencies = project["dependency-groups"]["dev"]
    quoin = [
        dependency
        for dependency in dev_dependencies
        if dependency.lower().replace("_", "-").startswith("quoin-devtools")
    ]
    assert quoin == ["quoin-devtools==0.1.0"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages = [entry for entry in lock["package"] if entry["name"] == "quoin-devtools"]
    assert len(packages) == 1
    package = packages[0]
    assert package["version"] == "0.1.0"
    assert package["source"] == {"registry": "https://pypi.org/simple"}
    assert package.get("dependencies", []) == []
    assert package["wheels"], "uv.lock carries no hashed wheel for quoin-devtools"


def test_migration_lint_script_delegates_to_shared_package() -> None:
    source = MIGRATION_LINT_SCRIPT.read_text(encoding="utf-8")
    assert "from quoin_devtools.migration_lint import" in source
    assert dispatch_migration_lint.LintIssue is shared_migration_lint.LintIssue
    assert dispatch_migration_lint.lint_directory is shared_migration_lint.lint_directory
    assert (
        dispatch_migration_lint.lint_revision_source is shared_migration_lint.lint_revision_source
    )
    assert dispatch_migration_lint.RULES == shared_migration_lint.RULES
    for duplicate in (
        "def lint_revision_source",
        "def lint_directory",
        "def _call_violations",
        "RULES: dict[str, str] = {",
    ):
        assert duplicate not in source, duplicate


def test_migration_lint_keeps_dispatch_repo_path_config() -> None:
    config = dispatch_migration_lint.DISPATCH_CONFIG
    assert config.repo_root == ROOT
    assert config.resolved_versions_dir == ROOT / "alembic" / "versions"
    assert config.resolved_exemptions_path is None
    assert (ROOT / "alembic" / "migration_lint_exemptions.toml").is_file()


def test_migration_lint_cli_keeps_repo_default_and_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    assert dispatch_migration_lint.main([]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"migration-lint: OK ({ROOT / 'alembic' / 'versions'})\n"
    assert captured.err == ""

    assert dispatch_migration_lint.main([str(tmp_path / "missing")]) == 2
    error = capsys.readouterr()
    assert error.out == ""
    assert "migration-lint: Alembic versions directory not found" in error.err

    # Explicit relative paths keep the pre-migration relative output form.
    monkeypatch.chdir(ROOT)
    assert dispatch_migration_lint.main(["alembic/versions"]) == 0
    relative = capsys.readouterr()
    assert relative.out == "migration-lint: OK (alembic/versions)\n"
    assert relative.err == ""


def test_migration_lint_cli_honors_explicit_repo_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing-repo"
    assert dispatch_migration_lint.main(["--repo-root", str(missing)]) == 2
    error = capsys.readouterr()
    assert error.out == ""
    assert "migration-lint: Alembic versions directory not found" in error.err
    assert str(missing / "alembic" / "versions") in error.err

    repo = tmp_path / "repo"
    versions = repo / "alembic" / "versions"
    versions.mkdir(parents=True)
    (versions / "0001_test.py").write_text(
        "from __future__ import annotations\n\n"
        "from alembic import op\n\n"
        'revision = "0001"\n'
        "down_revision = None\n\n\n"
        "def upgrade() -> None:\n"
        '    op.drop_column("agents", "legacy")\n',
        encoding="utf-8",
    )
    assert dispatch_migration_lint.main(["--repo-root", str(repo)]) == 1
    violation = capsys.readouterr()
    assert "MIG001" in violation.out
    assert "migration-lint: 1 issue(s) found" in violation.err

    # Relative --exemptions resolves against the caller-supplied repo root.
    (repo / "custom_exemptions.toml").write_text(
        "[[exemptions]]\n"
        'file = "0001_test.py"\n'
        'rule = "MIG001"\n'
        'reason = "tmp repo fixture simulating a shipped revision"\n',
        encoding="utf-8",
    )
    assert (
        dispatch_migration_lint.main(
            ["--repo-root", str(repo), "--exemptions", "custom_exemptions.toml"]
        )
        == 0
    )
    fixed = capsys.readouterr()
    assert fixed.out == f"migration-lint: OK ({versions})\n"
    assert fixed.err == ""


def test_ci_parity_tests_delegate_generic_parsing_to_package() -> None:
    source = CI_PARITY_TEST.read_text(encoding="utf-8")
    assert "from quoin_devtools.ci_parity import" in source
    for duplicate in (
        "def _run_commands",
        "def _verify_commands",
        "def _block_scalar",
        "_RUN_LINE =",
        "def _normalize(",
    ):
        assert duplicate not in source, duplicate


def test_verify_script_delegates_generic_helpers_to_shared_package() -> None:
    source = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "from quoin_devtools.verify import" in source
    for duplicate in (
        "def _docker_command",
        "def _docker_available",
        "def _mapped_port",
        "def _wait_until_ready",
        "_POSTGRES_IMAGE =",
        "def logical_lines",
        "def parse_env_prefix",
        "def resolve_executable",
    ):
        assert duplicate not in source, duplicate
    verify = _load_verify()
    assert verify.Step is shared_verify.Step
    assert verify.parse_steps is shared_verify.parse_steps
    assert verify.run_step is shared_verify.run_step
    assert verify.docker_available is shared_verify.docker_available
    assert verify.read_postgres_image is shared_verify.read_postgres_image
    assert verify.postgres_database is shared_verify.postgres_database


def test_verify_keeps_dispatch_commands_and_android_host_config() -> None:
    verify = _load_verify()
    assert verify.ROOT == ROOT
    steps = verify.parse_steps(verify.COMMANDS)
    by_name = {step.name: step for step in steps}
    assert by_name["Lockfile is current"] == shared_verify.Step(
        name="Lockfile is current", command="uv lock --check"
    )
    assert by_name["Test"].cwd == ""
    assert by_name["Generated API types are current"].cwd == "web"
    assert by_name["dispatch-mcp test"].cwd == "mcp/dispatch-mcp"
    assert by_name["dispatch-client test"].cwd == "clients/python"
    assert by_name["Android check"].cwd == "android"
    assert by_name["Android check"].command == "bash scripts/check.sh"
    assert (
        "^(android/|contracts/openapi-v1\\.json)"
        in by_name["Android change filter (CI-only)"].command
    )


def test_verify_postgres_image_reads_digest_pinned_compose(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    verify = _load_verify()
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    image = "postgres:19-alpine@sha256:" + "a" * 64
    (tmp_path / "compose.yaml").write_text(
        f"services:\n  postgres:\n    image: {image}\n", encoding="utf-8"
    )
    assert verify._postgres_image() == image
    (tmp_path / "compose.yaml").write_text(
        "services:\n  postgres:\n    image: postgres:19-alpine\n", encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="no digest-pinned postgres image to reuse"):
        verify._postgres_image()


def test_verify_postgres_database_adapter_preserves_dispatch_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify = _load_verify()
    monkeypatch.delenv(verify.TEST_DATABASE_URL_ENV, raising=False)
    monkeypatch.setattr(verify, "docker_available", lambda: True)
    image = "postgres:19-alpine@sha256:" + "a" * 64
    monkeypatch.setattr(verify, "_postgres_image", lambda: image)
    captured: dict[str, object] = {}
    exited = False

    @contextlib.contextmanager
    def fake_postgres_database(image_arg: str, **kwargs: object) -> Iterator[SimpleNamespace]:
        nonlocal exited
        captured["image"] = image_arg
        captured.update(kwargs)
        try:
            yield SimpleNamespace(
                url="postgresql+asyncpg://dispatch:pw@127.0.0.1:5433/dispatch_test"
            )
        finally:
            exited = True

    monkeypatch.setattr(verify, "postgres_database", fake_postgres_database)
    with verify._postgres_database() as url:
        assert url == "postgresql+asyncpg://dispatch:pw@127.0.0.1:5433/dispatch_test"
    assert exited is True
    assert captured == {
        "image": image,
        "user": "dispatch",
        "database": "dispatch_test",
        "scheme": "postgresql+asyncpg",
        "env_var": verify.TEST_DATABASE_URL_ENV,
        "container_prefix": "dispatch-test-postgres",
        "ready_timeout": 90,
        "purpose": "test suite",
        "example_url": "postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch_test",
        "echo": verify._echo,
    }


def test_verify_postgres_database_uses_env_url_without_docker_or_compose(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    verify = _load_verify()
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    url = "postgresql+asyncpg://dispatch:secret@127.0.0.1:5432/custom_test"
    monkeypatch.setenv(verify.TEST_DATABASE_URL_ENV, f"  {url}  ")
    with verify._postgres_database() as yielded:
        assert yielded == url
    captured = capsys.readouterr()
    assert "using DISPATCH_TEST_DATABASE_URL from the environment" in captured.out


def test_verify_postgres_database_no_url_no_docker_is_hard_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify = _load_verify()
    monkeypatch.delenv(verify.TEST_DATABASE_URL_ENV, raising=False)
    monkeypatch.setattr(verify, "docker_available", lambda: False)
    with pytest.raises(RuntimeError) as error:
        with verify._postgres_database():
            pytest.fail("_postgres_database must not yield without a database")
    assert str(error.value) == verify._NO_DATABASE_MESSAGE


def test_verify_postgres_database_rejects_non_postgres_env_url_without_docker_or_compose(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    verify = _load_verify()
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    monkeypatch.setattr(
        verify,
        "docker_available",
        lambda: pytest.fail("must not probe Docker when a URL is configured"),
    )
    monkeypatch.setenv(
        verify.TEST_DATABASE_URL_ENV,
        "mysql://dispatch:secret@127.0.0.1:3306/custom_test",
    )
    with pytest.raises(RuntimeError, match="PostgreSQL URL") as error:
        with verify._postgres_database():
            pytest.fail("_postgres_database must not yield a non-PostgreSQL URL")
    assert "secret" not in str(error.value)
    assert not (tmp_path / "compose.yaml").exists()


def test_quoin_devtools_client_pin_and_pypi_lock() -> None:
    project = tomllib.loads((CLIENT_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    dev_dependencies = project["dependency-groups"]["dev"]
    quoin = [
        dependency
        for dependency in dev_dependencies
        if dependency.lower().replace("_", "-").startswith("quoin-devtools")
    ]
    assert quoin == ["quoin-devtools==0.1.0"]
    lock = tomllib.loads((CLIENT_DIR / "uv.lock").read_text(encoding="utf-8"))
    packages = [entry for entry in lock["package"] if entry["name"] == "quoin-devtools"]
    assert len(packages) == 1
    package = packages[0]
    assert package["version"] == "0.1.0"
    assert package["source"] == {"registry": "https://pypi.org/simple"}
    assert package.get("dependencies", []) == []
    assert package["wheels"], "clients/python/uv.lock carries no hashed quoin-devtools wheel"


def test_openapi_export_delegates_render_check_to_shared_package(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import app.__main__ as entrypoint

    source = OPENAPI_ENTRYPOINT.read_text(encoding="utf-8")
    assert "from quoin_devtools.openapi import" in source
    assert "json.dumps" not in source
    assert "rendered =" not in source

    freshness = OPENAPI_FRESHNESS_TEST.read_text(encoding="utf-8")
    assert "from quoin_devtools.openapi import" in freshness
    assert "json.dumps" not in freshness

    target = tmp_path / "openapi.json"
    monkeypatch.setattr(entrypoint, "OPENAPI_PATH", target)
    assert entrypoint.export_openapi() == 0
    written = target.read_text(encoding="utf-8")
    assert '"openapi"' in written
    assert entrypoint.export_openapi(check=True) == 0
    assert target.read_text(encoding="utf-8") == written

    stale = written + " "
    target.write_text(stale, encoding="utf-8")
    assert entrypoint.export_openapi(check=True) == 1
    assert target.read_text(encoding="utf-8") == stale
    capsys.readouterr()


def test_client_scripts_delegate_generic_helpers_to_shared_package() -> None:
    generate = CLIENT_GENERATE_SCRIPT.read_text(encoding="utf-8")
    assert "from quoin_devtools.client import" in generate
    for duplicate in (
        "def build_command",
        "def _ruff",
        "DEFAULT_GENERATOR_OPTIONS",
        "datamodel_code_generator",
    ):
        assert duplicate not in generate, duplicate

    contract = CLIENT_CONTRACT_SCRIPT.read_text(encoding="utf-8")
    assert "from quoin_devtools.client import" in contract
    for duplicate in (
        "class ContractReport",
        "def _normalize",
        "def _schema_index",
        "def _resolve_ref",
        "def _declared_path_parameters",
    ):
        assert duplicate not in contract, duplicate


def test_client_wheel_checks_use_shared_distribution_cli() -> None:
    ci = CI_WORKFLOW.read_text(encoding="utf-8")
    assert "run: uv run quoin-check-wheel" in ci
    assert "forbidden wheel entries" not in ci

    publish = PUBLISH_CLIENT_WORKFLOW.read_text(encoding="utf-8")
    assert "run: uv run --frozen quoin-check-wheel" in publish
    assert "forbidden wheel entries" not in publish

    verify = _load_verify()
    steps = {step.name: step for step in verify.parse_steps(verify.COMMANDS)}
    assert steps["dispatch-client wheel contents"].cwd == "clients/python"
    assert steps["dispatch-client wheel contents"].command == "uv run quoin-check-wheel"


def test_app_entrypoint_import_does_not_require_dev_only_package() -> None:
    """`python -m app` must import without quoin-devtools (production --no-dev)."""
    script = textwrap.dedent(
        """
        import sys

        class BlockQuoinDevtools:
            def find_spec(self, fullname, path=None, target=None):
                if fullname == "quoin_devtools" or fullname.startswith("quoin_devtools."):
                    raise ModuleNotFoundError(
                        f"No module named {fullname!r}", name=fullname
                    )
                return None

        sys.meta_path.insert(0, BlockQuoinDevtools())
        import app.__main__ as entrypoint

        assert "quoin_devtools" not in sys.modules
        assert callable(entrypoint.main)
        assert callable(entrypoint.export_openapi)
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


class _FakeScalarResult:
    def __init__(self, value: str) -> None:
        self.value = value

    def scalar_one(self) -> str:
        return self.value


class _FakeConnection:
    def __init__(self, name: str) -> None:
        self.name = name

    async def __aenter__(self) -> _FakeConnection:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def execute(self, statement: object) -> _FakeScalarResult:
        assert "current_database()" in str(statement)
        return _FakeScalarResult(self.name)


class _FakeEngine:
    def __init__(self, name: str) -> None:
        self.name = name

    def connect(self) -> _FakeConnection:
        return _FakeConnection(self.name)


def test_conftest_delegates_database_guard_url_and_truncate_helpers() -> None:
    source = CONFTEST.read_text(encoding="utf-8")
    assert "from quoin_devtools.pytest_helpers import require_destructive_database_url" in source
    assert "require_destructive_database_url(" in source
    for shared_name in ("DestructiveDatabaseError", "ensure_destructive_database_name"):
        assert shared_name in source, shared_name
    assert "truncate_sql(Base.metadata.sorted_tables)" in source
    for duplicate in (
        "from urllib.parse import",
        "urlparse(",
        "def _destructive_database_allowed",
        "_TEST_DATABASE_MARKER",
        'for prefix in ("postgresql://", "postgres://")',
    ):
        assert duplicate not in source, duplicate
    for host_owned in (
        'TEST_DATABASE_URL_ENV = "DISPATCH_TEST_DATABASE_URL"',
        'DESTRUCTIVE_OVERRIDE_ENV = "DISPATCH_TEST_ALLOW_DESTRUCTIVE"',
        "SELECT current_database()",
        "DROP SCHEMA public CASCADE",
        "def _clean_settings_env(",
        "def app(",
        "def client(",
        "def database_url(",
        "def db_engine(",
        "def empty_database(",
        "def db_session(",
        "def authed_client(",
    ):
        assert host_owned in source, host_owned
    assert shared_pytest_helpers.__name__ == "quoin_devtools.pytest_helpers"
    assert shared_testing.__name__ == "quoin_devtools.testing"


def test_conftest_truncate_sql_uses_shared_builder_and_keeps_all_tables() -> None:
    import tests.conftest as conftest

    expected = shared_testing.truncate_sql(conftest.Base.metadata.sorted_tables)
    assert conftest._TRUNCATE_SQL == expected
    assert conftest._TRUNCATE_SQL.startswith("TRUNCATE ")
    assert conftest._TRUNCATE_SQL.endswith(" RESTART IDENTITY CASCADE")
    for table in conftest.Base.metadata.sorted_tables:
        assert shared_testing.quote_identifier(table.name) in conftest._TRUNCATE_SQL


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgresql+asyncpg://guard:secret@127.0.0.1:5432/dispatch_test",
            "postgresql+asyncpg://guard:secret@127.0.0.1:5432/dispatch_test",
        ),
        (
            "postgresql://guard:secret@127.0.0.1:5432/dispatch_test",
            "postgresql+asyncpg://guard:secret@127.0.0.1:5432/dispatch_test",
        ),
        (
            "postgres://guard:secret@127.0.0.1:5432/dispatch_test",
            "postgresql+asyncpg://guard:secret@127.0.0.1:5432/dispatch_test",
        ),
        (
            "  postgresql://guard@127.0.0.1:5432/dispatch_test_ci  ",
            "postgresql+asyncpg://guard@127.0.0.1:5432/dispatch_test_ci",
        ),
        (
            "postgresql+psycopg://guard@127.0.0.1:5432/dispatch_test",
            "postgresql+asyncpg://guard@127.0.0.1:5432/dispatch_test",
        ),
    ],
)
def test_conftest_database_url_normalizes_to_asyncpg(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: str
) -> None:
    import tests.conftest as conftest

    monkeypatch.setenv(conftest.TEST_DATABASE_URL_ENV, raw)
    monkeypatch.delenv(conftest.DESTRUCTIVE_OVERRIDE_ENV, raising=False)
    assert conftest._test_database_url() == expected


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_conftest_database_url_fails_closed_when_missing(
    monkeypatch: pytest.MonkeyPatch, raw: str | None
) -> None:
    import tests.conftest as conftest

    if raw is None:
        monkeypatch.delenv(conftest.TEST_DATABASE_URL_ENV, raising=False)
    else:
        monkeypatch.setenv(conftest.TEST_DATABASE_URL_ENV, raw)
    with pytest.raises(pytest.UsageError) as error:
        conftest._test_database_url()
    assert str(error.value) == conftest._MISSING_URL_MESSAGE


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (
            "mysql://guard:super-secret-password@127.0.0.1:3306/dispatch_test",
            "must be a PostgreSQL URL",
        ),
        ("not-a-postgres-url-super-secret-password", "is not a PostgreSQL URL"),
    ],
)
def test_conftest_database_url_rejects_non_postgres_without_leaking_credentials(
    monkeypatch: pytest.MonkeyPatch, raw: str, message: str
) -> None:
    import tests.conftest as conftest

    monkeypatch.setenv(conftest.TEST_DATABASE_URL_ENV, raw)
    monkeypatch.delenv(conftest.DESTRUCTIVE_OVERRIDE_ENV, raising=False)
    with pytest.raises(pytest.UsageError) as error:
        conftest._test_database_url()
    rendered = str(error.value)
    assert message in rendered
    assert "super-secret-password" not in rendered
    assert "guard:" not in rendered


def test_conftest_database_url_rejects_live_database_and_requires_exact_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tests.conftest as conftest

    url = "postgresql://guard:super-secret-password@127.0.0.1:5432/dispatch_prod"
    monkeypatch.setenv(conftest.TEST_DATABASE_URL_ENV, url)
    monkeypatch.delenv(conftest.DESTRUCTIVE_OVERRIDE_ENV, raising=False)
    with pytest.raises(pytest.UsageError) as error:
        conftest._test_database_url()
    rendered = str(error.value)
    assert "Refusing destructive test fixtures" in rendered
    assert "dispatch_prod" in rendered
    assert "contains '_test'" in rendered
    assert f"{conftest.DESTRUCTIVE_OVERRIDE_ENV}=1" in rendered
    assert "super-secret-password" not in rendered
    assert "guard:" not in rendered

    for value in ("", "0", "true", "yes", "2"):
        monkeypatch.setenv(conftest.DESTRUCTIVE_OVERRIDE_ENV, value)
        with pytest.raises(pytest.UsageError, match="Refusing destructive test fixtures"):
            conftest._test_database_url()

    monkeypatch.setenv(conftest.DESTRUCTIVE_OVERRIDE_ENV, " 1 ")
    assert conftest._test_database_url() == url.replace("postgresql://", "postgresql+asyncpg://", 1)


async def test_conftest_engine_guard_checks_connected_database_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tests.conftest as conftest

    monkeypatch.delenv(conftest.DESTRUCTIVE_OVERRIDE_ENV, raising=False)
    engine: Any = _FakeEngine("dispatch_prod")
    with pytest.raises(pytest.UsageError) as error:
        await conftest.ensure_destructive_database(engine)
    rendered = str(error.value)
    assert "Refusing destructive test fixtures" in rendered
    assert "dispatch_prod" in rendered
    assert "contains '_test'" in rendered
    assert f"{conftest.DESTRUCTIVE_OVERRIDE_ENV}=1" in rendered

    test_engine: Any = _FakeEngine("dispatch_test")
    test_ci_engine: Any = _FakeEngine("dispatch_test_ci")
    await conftest.ensure_destructive_database(test_engine)
    await conftest.ensure_destructive_database(test_ci_engine)

    monkeypatch.setenv(conftest.DESTRUCTIVE_OVERRIDE_ENV, "1")
    await conftest.ensure_destructive_database(engine)


def test_conftest_database_url_configured_helper_preserves_skip_marker_semantics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tests.conftest as conftest

    monkeypatch.delenv(conftest.TEST_DATABASE_URL_ENV, raising=False)
    assert conftest.database_url_configured() is False
    monkeypatch.setenv(conftest.TEST_DATABASE_URL_ENV, "")
    assert conftest.database_url_configured() is False
    monkeypatch.setenv(conftest.TEST_DATABASE_URL_ENV, "postgresql://guard@127.0.0.1/dispatch_test")
    assert conftest.database_url_configured() is True


def test_test_modules_use_conftest_test_database_helpers() -> None:
    offenders: list[str] = []
    self_path = Path(__file__).resolve()
    for path in sorted((ROOT / "tests").glob("*.py")):
        if path.resolve() in {CONFTEST.resolve(), self_path}:
            continue
        source = path.read_text(encoding="utf-8")
        if any(
            token in source
            for token in (
                'os.environ.get("DISPATCH_TEST_DATABASE_URL"',
                'os.environ["DISPATCH_TEST_DATABASE_URL"]',
                'environ.get("DISPATCH_TEST_DATABASE_URL"',
            )
        ):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_scratch_database_helpers_use_shared_quote_identifier() -> None:
    guard_source = DB_GUARD_TEST.read_text(encoding="utf-8")
    assert "from quoin_devtools.testing import quote_identifier" in guard_source
    assert "CREATE DATABASE {quote_identifier(name)}" in guard_source
    assert "DROP DATABASE {quote_identifier(name)} WITH (FORCE)" in guard_source
    assert 'CREATE DATABASE "' not in guard_source

    backup_source = BACKUP_TEST.read_text(encoding="utf-8")
    assert "from quoin_devtools.testing import quote_identifier" in backup_source
    assert "from tests.conftest import _test_database_url" in backup_source
    assert "database_url_configured" not in backup_source
    assert "_REAL_PG_SKIP" not in backup_source
    assert "quote_identifier(src_db)" in backup_source
    assert "quote_identifier(dst_db)" in backup_source
    assert "quote_identifier(db_name)" in backup_source
    assert "return make_url(_test_database_url())" in backup_source
    assert 'CREATE DATABASE "' not in backup_source
