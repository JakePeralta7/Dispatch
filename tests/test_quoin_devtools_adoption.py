"""Adoption contract for shared `quoin-devtools` dev/CI tooling.

Dispatch keeps host-owned configuration (migration exemption registry and
repo-root-anchored paths, verify COMMANDS table and Android/Windows host tests);
the generic AST lint rules, CLI, workflow parsing and parity comparison come
from the exact-pinned package.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from quoin_devtools import migration_lint as shared_migration_lint

import scripts.migration_lint as dispatch_migration_lint

ROOT = Path(__file__).resolve().parents[1]
MIGRATION_LINT_SCRIPT = ROOT / "scripts" / "migration_lint.py"
CI_PARITY_TEST = ROOT / "tests" / "test_ci_parity.py"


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
