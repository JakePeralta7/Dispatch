"""Policy-configuration, delegation and golden-fixture tests for redaction.

The credential-shape rules, recursive value redactor, log-record filter and
scoped exemption mechanism live in the exact-pinned shared ``quoin-web``
package (ADR 0030). ``app/log_redaction.py`` keeps Dispatch's public wrappers
and the one host policy configuration: the default ``[REDACTED]`` placeholder
and the exact ``dispatch.auth.setup`` bootstrap emission allowance.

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
from quoin_web import DEFAULT_PLACEHOLDER, LogExemption, RedactionPolicy
from quoin_web import RESERVED as SHARED_RESERVED

import app.log_redaction as log_redaction
from app.log_redaction import (
    BOOTSTRAP_EXEMPTION,
    BOOTSTRAP_LOGGER,
    BOOTSTRAP_TEMPLATE,
    POLICY,
    RedactionFilter,
    _is_bootstrap_emission,
    redact_text,
    redact_value,
)

APP_ROOT = Path(__file__).resolve().parents[1] / "app"
REDACTION_OWNER = "log_redaction.py"

#: Package-owned rule internals that must not be reimplemented in the host.
PACKAGE_OWNED_SYMBOLS = {
    "_SENSITIVE_KEY",
    "_SENSITIVE_VALUE",
    "_URL_USERINFO",
    "_BEARER",
    "_QUOTED",
    "_QUOTED_SECRET",
    "_AUTH_SCHEME_LINE",
    "_HEADER_KEY_VALUE",
    "_KEY_VALUE",
    "_redact_quoted",
    "RESERVED",
}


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


def test_redaction_policy_is_shared_configuration() -> None:
    assert isinstance(POLICY, RedactionPolicy)
    assert POLICY.placeholder == DEFAULT_PLACEHOLDER == "[REDACTED]"
    assert type(POLICY).__name__ == "_DispatchRedactionPolicy"
    assert len(POLICY.exemptions) == 1
    exemption = POLICY.exemptions[0]
    assert isinstance(exemption, LogExemption)
    assert exemption is BOOTSTRAP_EXEMPTION
    assert exemption.logger_name == BOOTSTRAP_LOGGER == "dispatch.auth.setup"
    assert exemption.message_template == BOOTSTRAP_TEMPLATE == "setup_token=%s"
    assert exemption.message_prefix is None
    assert log_redaction.RESERVED is SHARED_RESERVED


def test_host_does_not_redefine_package_redaction_rules() -> None:
    offenders: dict[str, set[str]] = {}
    for path in sorted(APP_ROOT.rglob("*.py")):
        defined = _defined_names(ast.parse(path.read_text(encoding="utf-8")))
        owned = defined & PACKAGE_OWNED_SYMBOLS
        if owned:
            offenders[path.relative_to(APP_ROOT).as_posix()] = owned
    assert not offenders, f"package-owned redaction symbols redefined: {offenders}"
    # Host wrappers remain thin delegations over the shared policy.
    defined = _defined_names(ast.parse((APP_ROOT / REDACTION_OWNER).read_text(encoding="utf-8")))
    for symbol in ("redact_text", "redact_value", "_is_bootstrap_emission", "RedactionFilter"):
        assert symbol in defined
    assert "class _DispatchRedactionPolicy(RedactionPolicy)" in (
        (APP_ROOT / REDACTION_OWNER).read_text(encoding="utf-8")
    )
    assert "def _redact_quoted" not in (APP_ROOT / REDACTION_OWNER).read_text(encoding="utf-8")


def test_logging_config_reexports_the_public_hook() -> None:
    from app import logging_config

    assert logging_config.redact_text is log_redaction.redact_text
    assert logging_config.redact_value is log_redaction.redact_value
    assert logging_config.RedactionFilter is log_redaction.RedactionFilter
    assert logging_config.RESERVED is log_redaction.RESERVED


def test_redaction_module_only_imports_stdlib_and_quoin_web() -> None:
    imports = _resolved_imports(APP_ROOT / REDACTION_OWNER)

    assert not {name for name in imports if name == "app" or name.startswith("app.")}, imports
    roots = {name.split(".")[0] for name in imports}
    assert roots <= (set(sys.stdlib_module_names) | {"quoin_web"}), roots - set(
        sys.stdlib_module_names
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "connect postgres://user:hunter2@db/app",
            "connect postgres://user:[REDACTED]@db/app",
        ),
        ("Bearer sk-live-abc.DEF_123", "Bearer [REDACTED]"),
        ("password=hunter2 user=alice", "password=[REDACTED] user=alice"),
        # Shared policy preserves the original key/value separator.
        ("api_key: abc123", "api_key: [REDACTED]"),
        ("short 'identifier' stays", "short 'identifier' stays"),
        ("request handled in 12ms", "request handled in 12ms"),
        ('{"password": "hunter2"}', '{"password": [REDACTED]}'),
        ('{"nested": {"api_key": "abc"}}', '{"nested": {"api_key": [REDACTED]}}'),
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
        # Header-style credentials and auth scheme lines.
        ("X-API-Key: abc123", "abc123"),
        ("Proxy-Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("Cookie: dispatch_session=xyzsecret", "xyzsecret"),
        ("Authorization: Digest username=x, response=y", "username=x"),
        ("Authorization: Negotiate abcdef", "abcdef"),
    ],
)
def test_redact_text_fleet_fixture_vocabulary(raw: str, secret: str) -> None:
    redacted = redact_text(raw)
    assert secret not in redacted, redacted
    assert "[REDACTED]" in redacted


def test_redact_text_leaves_plain_text_alone() -> None:
    text = "GET /api/v1/tasks/6f1c -> 200 in 12.5ms"
    assert redact_text(text) == text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Legacy host boundary: complete sensitive-key value until whitespace
        # or '&' (quoin-web 0.1.0 stops at comma/semicolon/quotes).
        ("password=hunter2,xyz", "password=[REDACTED]"),
        ("password=hunter2;xyz", "password=[REDACTED]"),
        ("password=hunter2,xyz;more", "password=[REDACTED]"),
        ("password=hunter2,xyz user=alice", "password=[REDACTED] user=alice"),
        ("api_key: abc,def", "api_key: [REDACTED]"),
        ("password=hunter2&user=alice", "password=[REDACTED]&user=alice"),
        ("password=O'Brien", "password=[REDACTED]"),
        ('password=abc"def', "password=[REDACTED]"),
        ('password="abc"def', "password=[REDACTED]"),
        ("password='abc'def", "password=[REDACTED]"),
        ('password="two words" trailing', "password=[REDACTED] trailing"),
        # Placeholder-prefixed values collapse to one placeholder (no suffix
        # bypass from attacker-controlled literal "[REDACTED]" text).
        ("password=[REDACTED]SECRET", "password=[REDACTED]"),
        ("password=[REDACTED],suffix", "password=[REDACTED]"),
        # Legacy URL userinfo: raw '?'/'#' in the password still redacts.
        (
            "connect postgres://user:p?w@db/app",
            "connect postgres://user:[REDACTED]@db/app",
        ),
        (
            "connect postgres://user:p#w@db/app?sslmode=require",
            "connect postgres://user:[REDACTED]@db/app?sslmode=require",
        ),
        (
            "connect postgres://user:[REDACTED]?SECRET@host/db",
            "connect postgres://user:[REDACTED]@host/db",
        ),
        (
            "connect postgres://user:[REDACTED]#SECRET@host/db",
            "connect postgres://user:[REDACTED]@host/db",
        ),
    ],
)
def test_host_policy_restores_legacy_credential_boundaries(raw: str, expected: str) -> None:
    assert redact_text(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"Authorization": "Token abc def"}', '{"Authorization": [REDACTED]}'),
        ('{"Cookie": "session=abc; other=def"}', '{"Cookie": [REDACTED]}'),
        ('{"X-API-Key": "abc123"}', '{"X-API-Key": [REDACTED]}'),
        ('{"Proxy-Authorization": "Basic xyz"}', '{"Proxy-Authorization": [REDACTED]}'),
        ('{"Set-Cookie": "a=b"}', '{"Set-Cookie": [REDACTED]}'),
        ('{"X-Auth-Token": "t"}', '{"X-Auth-Token": [REDACTED]}'),
        (
            '{"Authorization":"Token abc","Cookie":"a=b"}',
            '{"Authorization":[REDACTED],"Cookie":[REDACTED]}',
        ),
        (
            '{"nested": {"Authorization": "Token abc def"}}',
            '{"nested": {"Authorization": [REDACTED]}}',
        ),
        ('{"Authorization": [REDACTED]SECRET}', '{"Authorization": [REDACTED]}'),
        ('{"Authorization": Bearer abc def}', '{"Authorization": [REDACTED]}'),
        ('{"Authorization": Basic dXNlcjpwYXNz}', '{"Authorization": [REDACTED]}'),
        ('{"Authorization": abc,def}', '{"Authorization": [REDACTED]}'),
        ('{"Authorization": "abc"def}', '{"Authorization": [REDACTED]}'),
        ('{"Authorization": abc]SECRET}', '{"Authorization": [REDACTED]}'),
        (
            '{"Authorization": Bearer abc[1]SECRET}',
            '{"Authorization": [REDACTED]}',
        ),
        ('{"Authorization": "abc"]SECRET}', '{"Authorization": [REDACTED]}'),
        ('{"Cookie": a=[1]; b=secret}', '{"Cookie": [REDACTED]}'),
        ('{"Cookie": "a=[1]; b=secret"}', '{"Cookie": [REDACTED]}'),
        (
            '{"Authorization": "abc"def, "Cookie": "x"}',
            '{"Authorization": [REDACTED], "Cookie": [REDACTED]}',
        ),
        (
            '{"Authorization": Bearer abc def, "Cookie": "x"}',
            '{"Authorization": [REDACTED], "Cookie": [REDACTED]}',
        ),
        (
            '{"Authorization": "abc"]SECRET, "Cookie": "x"}',
            '{"Authorization": [REDACTED], "Cookie": [REDACTED]}',
        ),
        (
            '{"Authorization": "abc", "Cookie": "x"}',
            '{"Authorization": [REDACTED], "Cookie": [REDACTED]}',
        ),
    ],
)
def test_redact_text_preserves_json_delimiters_for_header_keys(raw: str, expected: str) -> None:
    assert redact_text(raw) == expected
    assert redact_text(redact_text(raw)) == expected


def test_legacy_boundary_cleanup_is_scoped_to_sensitive_keys() -> None:
    # Quoted prose after a non-sensitive key keeps its trailing punctuation;
    # only the quoted secret phrase is redacted (old host behavior).
    assert redact_text('note="my token is hunter2",foo') == "note=[REDACTED],foo"
    assert redact_text('note=hello"world') == 'note=hello"world'


@pytest.mark.parametrize(
    "raw",
    [
        "password=hunter2,xyz",
        "password=O'Brien",
        'password="abc"def',
        'note="my token is hunter2",foo',
        '{"password":"hunter2"}',
        '{"password": "hunter2"}',
        '{"nested":{"api_key":"abc"}}',
        '{"password":[REDACTED]}',
        '{"Authorization": "Token abc def"}',
        '{"Authorization": Bearer abc def}',
        '{"Authorization": Basic dXNlcjpwYXNz}',
        '{"Authorization": abc,def}',
        '{"Authorization": "abc"def}',
        '{"Authorization": abc]SECRET}',
        '{"Authorization": Bearer abc[1]SECRET}',
        '{"Authorization": "abc"]SECRET}',
        '{"Cookie": a=[1]; b=secret}',
        '{"Cookie": "session=abc; other=def"}',
        '{"X-API-Key": "abc123"}',
        "password=[REDACTED]",
        "password=[REDACTED]SECRET",
        "connect postgres://user:p?w@db/app",
        "connect postgres://user:[REDACTED]?SECRET@host/db",
        "Authorization: Digest username=x, response=y",
    ],
)
def test_redact_text_is_idempotent(raw: str) -> None:
    once = redact_text(raw)
    assert redact_text(once) == once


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


def test_redact_value_redacts_unknown_object_text() -> None:
    class Secretish:
        def __str__(self) -> str:
            return "password=hunter2"

    assert redact_value({"items": ("token=abc", Secretish())}) == {
        "items": ("token=[REDACTED]", "password=[REDACTED]"),
    }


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
    assert _is_bootstrap_emission(_record(BOOTSTRAP_LOGGER, BOOTSTRAP_TEMPLATE, ("tok",)))
    assert not _is_bootstrap_emission(_record("dispatch.test", BOOTSTRAP_TEMPLATE, ("tok",)))
    assert not _is_bootstrap_emission(
        _record(BOOTSTRAP_LOGGER, "setup_token=%s other_token=%s", ("a", "b"))
    )


def test_setup_token_exemption_protects_only_the_token_field() -> None:
    record = _record(BOOTSTRAP_LOGGER, BOOTSTRAP_TEMPLATE, ("tok-bootstrap-1 token=leaked",))
    record.__dict__["api_key"] = "planted-secret"
    record.exc_info = None
    assert RedactionFilter().filter(record) is True
    assert POLICY.render_message(record) == "setup_token=tok-bootstrap-1 token=[REDACTED]"
    assert record.__dict__["api_key"] == "[REDACTED]"
    assert record.msg == "setup_token=tok-bootstrap-1 token=[REDACTED]"
    assert record.args is None
