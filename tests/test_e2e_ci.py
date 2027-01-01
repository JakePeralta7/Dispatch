"""E2E CI wiring: mocked Playwright suite plus a real-backend critical journey.

The real-backend spec must stay mock-free (no page.route/routeWebSocket) and
free of fixed sleeps, and CI/verify must run both the mocked suite and the
real journey against PostgreSQL 19.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from quoin_devtools.ci_parity import extract_commands_ast, parse_workflow_steps

ROOT = Path(__file__).resolve().parents[1]
CI_PATH = ROOT / ".github" / "workflows" / "ci.yml"
VERIFY_PATH = ROOT / "tools" / "verify.py"
REAL_SPEC_PATH = ROOT / "web" / "e2e" / "real" / "critical-journey.spec.ts"
MOCKED_CONFIG_PATH = ROOT / "web" / "playwright.config.ts"
REAL_CONFIG_PATH = ROOT / "web" / "playwright.real.config.ts"
BACKEND_SCRIPT_PATH = ROOT / "web" / "scripts" / "start-e2e-backend.mjs"


def _job_block(text: str, job: str) -> str:
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line == f"  {job}:")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("  ") and not lines[i].startswith("   ") and lines[i].endswith(":"):
            end = i
            break
    return "\n".join(lines[start:end])


def _load_verify() -> ModuleType:
    spec = importlib.util.spec_from_file_location("dispatch_verify_e2e", VERIFY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ci_runs_mocked_and_real_e2e_against_postgres() -> None:
    text = CI_PATH.read_text(encoding="utf-8")
    block = _job_block(text, "frontend")
    assert "postgres:19-alpine@sha256:" in block
    assert "POSTGRES_DB: dispatch_test" in block
    assert "DISPATCH_E2E_DATABASE_URL: postgresql+asyncpg://" in block
    steps = {step.name: step for step in parse_workflow_steps(text) if step.name is not None}
    for name in (
        "Install Playwright browser (CI-only)",
        "Web E2E (mocked)",
        "Web E2E (real backend)",
    ):
        assert steps[name].job == "frontend"
        assert steps[name].cwd == "web"


def test_verify_runs_both_suites_and_binds_e2e_to_its_database() -> None:
    text = VERIFY_PATH.read_text(encoding="utf-8")
    steps = {step.name: step for step in extract_commands_ast(text)}
    assert steps["Web E2E (mocked)"].cwd == "web"
    assert steps["Web E2E (real backend)"].cwd == "web"
    module = _load_verify()
    env_var, _purpose, _prefix = module._DATABASE_STEPS[module._REAL_E2E_STEP]
    assert env_var == module.E2E_DATABASE_URL_ENV == "DISPATCH_E2E_DATABASE_URL"


def test_verify_e2e_database_rejects_non_postgres_url_without_leaking_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_verify()
    secret = "e2e-secret-value"
    monkeypatch.setenv(
        module.E2E_DATABASE_URL_ENV,
        f"mysql://dispatch:{secret}@127.0.0.1:3306/dispatch_test",
    )
    with pytest.raises(RuntimeError) as error:
        with module._postgres_database(
            env_var=module.E2E_DATABASE_URL_ENV,
            purpose="real-backend E2E suite",
            container_prefix="dispatch-e2e-postgres",
        ):
            pass  # pragma: no cover - the context manager must fail before yielding
    assert "PostgreSQL URL" in str(error.value)
    assert secret not in str(error.value)


def test_real_e2e_spec_is_mock_free_and_has_no_fixed_sleeps() -> None:
    spec = REAL_SPEC_PATH.read_text(encoding="utf-8")
    assert "page.route(" not in spec
    assert "routeWebSocket" not in spec
    assert "waitForTimeout" not in spec
    assert "getByRole(" in spec
    assert "getByLabel(" in spec


def test_real_e2e_config_uses_real_backend_and_mocked_config_excludes_it() -> None:
    real_config = REAL_CONFIG_PATH.read_text(encoding="utf-8")
    assert "testDir: './e2e/real'" in real_config
    assert "node scripts/start-e2e-backend.mjs" in real_config
    assert "http://127.0.0.1:5318/api/v1/healthz" in real_config
    mocked_config = MOCKED_CONFIG_PATH.read_text(encoding="utf-8")
    assert "testIgnore: ['**/real/**']" in mocked_config
    server = BACKEND_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "endsWith('_test')" in server
    assert "setup_token" in server
