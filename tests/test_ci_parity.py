"""CI parity: the commands in `tools/verify.py` and `ci.yml` must match.

Workflow/job/step parsing and command comparison come from the exact-pinned
`quoin_devtools.ci_parity` package. This file keeps Dispatch's host invariants:
the bidirectional parity gate (including working directories and CI-only
Android steps), Android path filtering/SDK detection, and Windows Git Bash
selection from `tools/verify.py`.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from quoin_devtools.ci_parity import (
    assert_ci_parity,
    check_ci_parity,
    extract_commands_ast,
    parse_workflow_commands,
    parse_workflow_steps,
)

ROOT = Path(__file__).resolve().parents[1]
CI_PATH = ROOT / ".github" / "workflows" / "ci.yml"
VERIFY_PATH = ROOT / "tools" / "verify.py"


def test_verify_and_ci_commands_match() -> None:
    ci_commands = parse_workflow_commands(CI_PATH.read_text(encoding="utf-8"))
    verify_steps = extract_commands_ast(VERIFY_PATH.read_text(encoding="utf-8"))
    assert ci_commands, "parsed no run: commands from ci.yml"
    assert verify_steps, "parsed no commands from tools/verify.py"
    report = assert_ci_parity([CI_PATH], VERIFY_PATH)
    assert report.ok


def test_parser_handles_multiline_block_scalars() -> None:
    sample = (
        "jobs:\n"
        "  x:\n"
        "    steps:\n"
        "      - run: |\n"
        "          first line\n"
        "            second line\n"
        "      - run: third\n"
    )
    assert parse_workflow_commands(sample) == ["first line\n  second line", "third"]


def test_added_ci_command_is_reported_missing(tmp_path: Path) -> None:
    """Demonstrate the red path without mutating the committed ci.yml."""
    original = CI_PATH.read_text(encoding="utf-8")
    step = "      - name: Lockfile is current\n        run: uv lock --check\n"
    assert step in original
    mutated = tmp_path / "ci.yml"
    mutated.write_text(
        original.replace(
            step,
            "      - name: Brand new check\n        run: uv run a-brand-new-step\n" + step,
            1,
        ),
        encoding="utf-8",
    )
    report = check_ci_parity([mutated], VERIFY_PATH)
    assert not report.ok
    assert [entry.command for entry in report.missing_in_verify] == ["uv run a-brand-new-step"]
    assert report.missing_in_workflow == ()


def test_verify_command_without_ci_step_is_reported_missing(tmp_path: Path) -> None:
    # count=1: the backend, dispatch-mcp and dispatch-client jobs all run
    # `uv lock --check`; only the first replacement creates a verify-only
    # command for the default working directory.
    original = VERIFY_PATH.read_text(encoding="utf-8")
    assert '"uv lock --check"' in original
    mutated = tmp_path / "verify.py"
    mutated.write_text(
        original.replace('"uv lock --check"', '"uv lock --check --brand-new"', 1),
        encoding="utf-8",
    )
    report = check_ci_parity([CI_PATH], mutated)
    assert not report.ok
    assert [entry.command for entry in report.missing_in_workflow] == [
        "uv lock --check --brand-new"
    ]


def test_working_directory_drift_is_reported_missing(tmp_path: Path) -> None:
    original = CI_PATH.read_text(encoding="utf-8")
    assert "        working-directory: web\n" in original
    mutated = tmp_path / "ci.yml"
    mutated.write_text(
        original.replace(
            "        working-directory: web\n",
            "        working-directory: apps/web\n",
            1,
        ),
        encoding="utf-8",
    )
    report = check_ci_parity([mutated], VERIFY_PATH)
    assert not report.ok
    assert [entry.cwd for entry in report.missing_in_workflow] == ["web"]
    assert [entry.cwd for entry in report.missing_in_verify] == ["apps/web"]


def test_android_job_is_path_filtered_and_mirrored() -> None:
    ci_text = CI_PATH.read_text(encoding="utf-8")
    assert "needs.changes.outputs.android == 'true'" in ci_text
    assert "^(android/|contracts/openapi-v1\\.json)" in ci_text
    assert "bash scripts/check.sh" in ci_text
    verify_text = VERIFY_PATH.read_text(encoding="utf-8")
    assert "bash scripts/check.sh" in verify_text
    # F2: an unavailable SDK is a loud incomplete, never a silent pass.
    assert "SKIPPED: Android SDK not installed" in verify_text

    ci_steps = {step.name: step for step in parse_workflow_steps(ci_text) if step.name is not None}
    assert ci_steps["Android check"].job == "android"
    assert ci_steps["Android check"].cwd == "android"
    assert ci_steps["Detect Android changes"].job == "changes"
    verify_steps = {step.name: step for step in extract_commands_ast(verify_text)}
    assert verify_steps["Android check"].cwd == "android"


def _load_verify():  # noqa: ANN202 - test helper
    import importlib.util

    spec = importlib.util.spec_from_file_location("dispatch_verify", VERIFY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_android_sdk_detection(monkeypatch, tmp_path) -> None:
    module = _load_verify()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.delenv("ANDROID_HOME", raising=False)
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    assert module._android_sdk_available() is False
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    assert module._android_sdk_available() is True
    monkeypatch.delenv("ANDROID_HOME")
    android = tmp_path / "android"
    android.mkdir()
    (android / "local.properties").write_text(f"sdk.dir={tmp_path}\n", encoding="utf-8")
    assert module._android_sdk_available() is True


def test_android_robolectric_gate_and_instrumented_policy_are_wired() -> None:
    script = (ROOT / "android" / "scripts" / "check.sh").read_text(encoding="utf-8")
    ps_script = (ROOT / "android" / "scripts" / "check.ps1").read_text(encoding="utf-8")
    assert "assembleDebugAndroidTest" in script
    assert "assembleDebugAndroidTest" in ps_script
    assert "testDebugUnitTest" in script
    workflow = (ROOT / ".github" / "workflows" / "android-instrumented.yml").read_text(
        encoding="utf-8"
    )
    assert "schedule:" in workflow
    assert "workflow_dispatch:" in workflow
    assert "permissions:\n  contents: read\n" in workflow
    assert "secrets" not in workflow
    uses_lines = [
        line.strip()
        for line in workflow.splitlines()
        if line.lstrip().startswith("- uses: ") or line.lstrip().startswith("uses: ")
    ]
    assert len(uses_lines) == 4
    pin = re.compile(r"(?:- )?uses:\s+\S+@[0-9a-f]{40}\s+#\s+v[\d.]+$")
    for line in uses_lines:
        assert pin.fullmatch(line), line
    for task in (
        ":core:connectedDebugAndroidTest",
        ":feature:auth:connectedDebugAndroidTest",
        ":app:connectedDebugAndroidTest",
    ):
        assert task in workflow


def test_android_check_command_prefers_git_bash_on_windows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _load_verify()
    monkeypatch.setattr(module, "os", SimpleNamespace(name="posix"))
    assert module._android_check_command("bash scripts/check.sh") == "bash scripts/check.sh"

    monkeypatch.setattr(module, "os", SimpleNamespace(name="nt"))
    git_bash = tmp_path / "bash.exe"
    git_bash.write_text("", encoding="utf-8")
    monkeypatch.setattr(module, "_GIT_BASH_CANDIDATES", (str(git_bash),))
    assert module._android_check_command("bash scripts/check.sh") == (
        f'"{git_bash}" scripts/check.sh'
    )
    monkeypatch.setattr(module, "_GIT_BASH_CANDIDATES", (str(tmp_path / "missing.exe"),))
    assert module._android_check_command("bash scripts/check.sh") == (
        "powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1"
    )
