"""CI parity: the commands in `tools/verify.py` and `ci.yml` must match.

The check is mechanical and bidirectional: parse the `run:` values out of
`.github/workflows/ci.yml` (inline values and `|` block scalars), extract
the command strings from the `COMMANDS` table in `tools/verify.py`, and
require the normalized sets to be equal. Adding a step to either file
without mirroring it in the other therefore fails this test.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI_PATH = ROOT / ".github" / "workflows" / "ci.yml"
VERIFY_PATH = ROOT / "tools" / "verify.py"

_RUN_LINE = re.compile(r"^(?P<prefix>[ ]*(?:-[ ]+)?)run:(?:[ ]+(?P<value>.*?))?[ ]*$")
_BLOCK_MARKERS = {"|", "|-", "|+", ">", ">-", ">+"}


def _normalize(text: str) -> str:
    return " ".join(text.split())


def _normalized_set(commands: list[str]) -> set[str]:
    return {_normalize(command) for command in commands if _normalize(command)}


def _missing(commands: list[str], available: set[str]) -> list[str]:
    return [command for command in commands if _normalize(command) not in available]


def _block_scalar(lines: list[str], start: int, parent_indent: int) -> tuple[str, int]:
    collected: list[str] = []
    block_indent: int | None = None
    index = start
    while index < len(lines):
        raw = lines[index]
        if not raw.strip():
            collected.append("")
            index += 1
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if block_indent is None:
            if indent <= parent_indent:
                break
            block_indent = indent
        elif indent < block_indent and indent <= parent_indent:
            break
        collected.append(raw[block_indent:] if indent >= block_indent else raw.strip())
        index += 1
    while collected and not collected[-1]:
        collected.pop()
    return "\n".join(collected), index


def _run_commands(ci_text: str) -> list[str]:
    lines = ci_text.splitlines()
    commands: list[str] = []
    index = 0
    while index < len(lines):
        match = _RUN_LINE.match(lines[index])
        if match is None:
            index += 1
            continue
        value = match.group("value")
        if value is None or value in _BLOCK_MARKERS:
            block, index = _block_scalar(lines, index + 1, len(match.group("prefix")))
            if block.strip():
                commands.append(block)
        else:
            commands.append(value)
            index += 1
    return commands


def _verify_commands(verify_text: str) -> list[str]:
    """Pull the command string (last element) out of each COMMANDS tuple."""
    tree = ast.parse(verify_text)
    for node in ast.walk(tree):
        if not isinstance(node, ast.AnnAssign | ast.Assign):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(t, ast.Name) and t.id == "COMMANDS" for t in targets):
            continue
        value = node.value
        if not isinstance(value, ast.List):
            continue
        commands: list[str] = []
        for entry in value.elts:
            if isinstance(entry, ast.Tuple) and entry.elts:
                last = entry.elts[-1]
                if isinstance(last, ast.Constant) and isinstance(last.value, str):
                    commands.append(last.value)
        return commands
    raise AssertionError("no COMMANDS table found in tools/verify.py")


def test_verify_and_ci_commands_match() -> None:
    ci_commands = _run_commands(CI_PATH.read_text(encoding="utf-8"))
    verify_commands = _verify_commands(VERIFY_PATH.read_text(encoding="utf-8"))
    assert ci_commands, "parsed no run: commands from ci.yml"
    assert verify_commands, "parsed no commands from tools/verify.py"

    ci_set = _normalized_set(ci_commands)
    verify_set = _normalized_set(verify_commands)
    problems: list[str] = []
    for label, commands, available in (
        ("in tools/verify.py but missing from .github/workflows/ci.yml", verify_commands, ci_set),
        ("in .github/workflows/ci.yml but missing from tools/verify.py", ci_commands, verify_set),
    ):
        missing = _missing(commands, available)
        if missing:
            problems.append(label + ":\n" + "\n".join(missing))
    assert not problems, "CI/verify command drift:\n" + "\n".join(problems)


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
    assert _run_commands(sample) == ["first line\n  second line", "third"]


def test_added_ci_command_is_reported_missing() -> None:
    """Demonstrate the red path without mutating the committed ci.yml."""
    ci_text = CI_PATH.read_text(encoding="utf-8") + "\n        run: uv run a-brand-new-step\n"
    verify_set = _normalized_set(_verify_commands(VERIFY_PATH.read_text(encoding="utf-8")))
    assert _missing(_run_commands(ci_text), verify_set) == ["uv run a-brand-new-step"]


def test_verify_command_without_ci_step_is_reported_missing() -> None:
    # count=1: the backend and dispatch-mcp jobs both run `uv lock --check`,
    # and only the first replacement creates a verify-only command.
    verify_text = VERIFY_PATH.read_text(encoding="utf-8").replace(
        '"uv lock --check"', '"uv lock --check --brand-new"', 1
    )
    ci_set = _normalized_set(_run_commands(CI_PATH.read_text(encoding="utf-8")))
    assert _missing(_verify_commands(verify_text), ci_set) == ["uv lock --check --brand-new"]


def test_android_job_is_path_filtered_and_mirrored() -> None:
    ci_text = CI_PATH.read_text(encoding="utf-8")
    assert "needs.changes.outputs.android == 'true'" in ci_text
    assert "^(android/|contracts/openapi-v1\\.json)" in ci_text
    assert "bash scripts/check.sh" in ci_text
    verify_text = VERIFY_PATH.read_text(encoding="utf-8")
    assert "bash scripts/check.sh" in verify_text
    # F2: an unavailable SDK is a loud incomplete, never a silent pass.
    assert "SKIPPED: Android SDK not installed" in verify_text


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
