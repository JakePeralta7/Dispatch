"""Host behavior around the shared ``quoin_devtools.verify`` step runner.

The generic argv runner lives in the exact-pinned package; these tests pin the
Dispatch wrapper's output, environment and exit-code behavior against it.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
VERIFY_PATH = ROOT / "tools" / "verify.py"


def _load_verify() -> ModuleType:
    spec = importlib.util.spec_from_file_location("dispatch_verify_tests", VERIFY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_run_step_preserves_multiline_stop_on_first_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    verify = _load_verify()
    marker = tmp_path / "marker.txt"
    write_marker = (
        f"{sys.executable} -c \"from pathlib import Path; Path({str(marker)!r}).write_text('ok')\""
    )
    fail = f'{sys.executable} -c "import sys; sys.exit(3)"'
    after = (
        f"{sys.executable} -c "
        f"\"from pathlib import Path; Path({str(marker)!r}).write_text('after')\""
    )
    code = verify._run_step("Multiline", f"{write_marker}\n{fail}\n{after}", cwd=tmp_path)
    assert code == 3
    assert marker.read_text(encoding="utf-8") == "ok"
    captured = capsys.readouterr()
    assert captured.out.startswith("==> Multiline\n")
    assert f"(cwd={tmp_path})" in captured.out
    assert "FAILED (3): Multiline" in captured.err


def test_run_step_propagates_env_and_redacts_env_prefix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    verify = _load_verify()
    script = (
        "import os, sys; "
        "sys.exit(0 if os.environ.get('DISPATCH_VERIFY_ENV_CHECK') == 'expected' else 4)"
    )
    env = {**os.environ, "DISPATCH_VERIFY_ENV_CHECK": "expected"}
    assert verify._run_step("Env", f'{sys.executable} -c "{script}"', cwd=tmp_path, env=env) == 0

    secret = "prefix-secret-value"
    prefix_script = (
        "import os, sys; "
        "sys.exit(0 if os.environ.get('DISPATCH_VERIFY_PREFIX_CHECK') == "
        "os.environ.get('EXPECTED_PREFIX') else 5)"
    )
    command = f'DISPATCH_VERIFY_PREFIX_CHECK={secret} {sys.executable} -c "{prefix_script}"'
    prefix_env = {**os.environ, "EXPECTED_PREFIX": secret}
    assert verify._run_step("Prefix", command, cwd=tmp_path, env=prefix_env) == 0
    output = capsys.readouterr().out
    assert "DISPATCH_VERIFY_PREFIX_CHECK=***" in output
    assert secret not in output


def test_main_reports_non_postgres_env_url_as_clean_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    verify = _load_verify()
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    monkeypatch.setattr(verify, "COMMANDS", [("Test", "uv run pytest -q")])
    monkeypatch.setenv(
        verify.TEST_DATABASE_URL_ENV,
        "mysql://dispatch:secret@127.0.0.1:3306/custom_test",
    )
    assert verify.main() == 1
    captured = capsys.readouterr()
    assert "using DISPATCH_TEST_DATABASE_URL from the environment" in captured.out
    assert captured.err.startswith("FAILED: ")
    assert "PostgreSQL URL" in captured.err
    assert "Traceback" not in captured.err
    assert "secret" not in captured.out + captured.err
