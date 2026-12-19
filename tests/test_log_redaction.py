"""Ownership, purity and golden-fixture tests for the redaction policy.

The redaction policy (credential-shape rules, the recursive value redactor,
the log-record filter and the one scoped setup-token exemption) lives in
exactly one module, app/log_redaction.py, which imports nothing from app.
app/logging_config.py re-exports the public names it still uses for the JSON
formatter and handler installation.

The golden fixtures are the fleet-shared URL/DSN/secret vocabulary also
pinned by Dossier (tests/test_log_redaction.py) and mcp-gateway
(tests/static/test_logging_redaction.py): they pin current behavior, not a
license to change the policy.
"""

from __future__ import annotations

import ast
import logging
import sys
from pathlib import Path

import pytest

from app.log_redaction import _is_bootstrap_emission, redact_text, redact_value

APP_ROOT = Path(__file__).resolve().parents[1] / "app"
REDACTION_OWNER = "log_redaction.py"

#: Every symbol the redaction module must be the ONLY definition site of.
REDACTION_SYMBOLS = {
    "RESERVED",
    "_SENSITIVE_KEY",
    "_SENSITIVE_VALUE",
    "_URL_USERINFO",
    "_BEARER",
    "_QUOTED",
    "_QUOTED_SECRET",
    "redact_text",
    "redact_value",
    "_redact_quoted",
    "_BOOTSTRAP_LOGGER",
    "_BOOTSTRAP_TEMPLATE",
    "_is_bootstrap_emission",
    "RedactionFilter",
}

_BOOTSTRAP_LOGGER = "dispatch.auth.setup"
_BOOTSTRAP_TEMPLATE = "setup_token=%s"


def _defined_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def _resolved_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    resolved: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            resolved.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            if module:
                resolved.add(module)
            for alias in node.names:
                resolved.add(f"{module}.{alias.name}" if module else alias.name)
    return resolved


def test_redaction_ownership() -> None:
    owners: dict[str, set[str]] = {}
    for path in sorted(APP_ROOT.rglob("*.py")):
        defined = _defined_names(ast.parse(path.read_text(encoding="utf-8")))
        owned = defined & REDACTION_SYMBOLS
        if owned:
            owners.setdefault(path.name, set()).update(owned)

    assert set(owners) == {REDACTION_OWNER}, f"redaction symbols defined in {owners}"
    assert owners[REDACTION_OWNER] == REDACTION_SYMBOLS


def test_logging_config_reexports_the_public_hook() -> None:
    from app import log_redaction, logging_config

    assert logging_config.redact_text is log_redaction.redact_text
    assert logging_config.redact_value is log_redaction.redact_value
    assert logging_config.RedactionFilter is log_redaction.RedactionFilter
    assert logging_config.RESERVED is log_redaction.RESERVED


def test_redaction_module_is_pure_stdlib() -> None:
    imports = _resolved_imports(APP_ROOT / REDACTION_OWNER)

    assert not {name for name in imports if name == "app" or name.startswith("app.")}, imports
    roots = {name.split(".")[0] for name in imports}
    assert roots <= set(sys.stdlib_module_names), roots - set(sys.stdlib_module_names)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "connect postgres://user:hunter2@db/app",
            "connect postgres://user:[REDACTED]@db/app",
        ),
        ("Bearer sk-live-abc.DEF_123", "Bearer [REDACTED]"),
        ("password=hunter2 user=alice", "password=[REDACTED] user=alice"),
        ("api_key: abc123", "api_key=[REDACTED]"),
        ("short 'identifier' stays", "short 'identifier' stays"),
        ("request handled in 12ms", "request handled in 12ms"),
    ],
)
def test_redact_text_golden(raw: str, expected: str) -> None:
    assert redact_text(raw) == expected


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        # URL userinfo and a full DSN.
        ("postgresql://dispatch:hunter2@db:5432/dispatch", "hunter2"),
        ("DATABASE_URL=postgresql://dispatch:hunter2@db:5432/dispatch", "hunter2"),
        ("database_url=postgres://user:hunter2@db/app", "hunter2"),
        # Key/value secrets, including the fleet-added key vocabulary.
        ("master_key=abc123", "abc123"),
        ("client_secret=s3cr3t", "s3cr3t"),
        ("Authorization=Bearer abc.def-123", "abc.def-123"),
        ("dispatch_session=xyzsecret", "xyzsecret"),
        ("csrf=csrfsecret1", "csrfsecret1"),
        # Quoted literals that name a secret.
        ('value "my token is hunter2" end', "hunter2"),
    ],
)
def test_redact_text_fleet_fixture_vocabulary(raw: str, secret: str) -> None:
    redacted = redact_text(raw)
    assert secret not in redacted, redacted
    assert "[REDACTED]" in redacted


def test_redact_text_leaves_plain_text_alone() -> None:
    text = "GET /api/v1/tasks/6f1c -> 200 in 12.5ms"
    assert redact_text(text) == text


def test_redact_value_golden() -> None:
    value = {
        "api_key": "x",
        "note": "token=abc",
        "nested": {"password": "y"},
        "items": ["secret=z"],
        "ok": 3,
    }
    assert redact_value(value) == {
        "api_key": "[REDACTED]",
        "note": "token=[REDACTED]",
        "nested": {"password": "[REDACTED]"},
        "items": ["secret=[REDACTED]"],
        "ok": 3,
    }


def test_redact_value_keeps_container_types_and_scalars() -> None:
    redacted = redact_value(("token=abc", 1, True, None))
    assert isinstance(redacted, tuple)
    assert redacted == ("token=[REDACTED]", 1, True, None)


def _record(name: str, msg: str, args: tuple[object, ...] = ()) -> logging.LogRecord:
    return logging.LogRecord(
        name=name,
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=args,
        exc_info=None,
    )


def test_bootstrap_exemption_unit() -> None:
    assert _is_bootstrap_emission(_record(_BOOTSTRAP_LOGGER, _BOOTSTRAP_TEMPLATE, ("tok",)))
    assert not _is_bootstrap_emission(_record("dispatch.test", _BOOTSTRAP_TEMPLATE, ("tok",)))
    assert not _is_bootstrap_emission(
        _record(_BOOTSTRAP_LOGGER, "setup_token=%s other_token=%s", ("a", "b"))
    )
