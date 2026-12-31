"""Adoption contract for shared `quoin-web` logging/redaction/request-id/problem helpers.

Dispatch keeps its host wire contract (the OpenAPI ``ErrorResponse`` model,
code-derived titles, status map, request-id carrier, list-valued ``AppError``
fields and safe unhandled 500), its service/version log identity, bootstrap
setup-token exemption, redaction policy configuration and request-id header
middleware; the RFC 9457 envelope, validation flattening, status helpers,
``AppError`` base, JSON/redaction/request-id helpers and installers come from
the exact-pinned package.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import quoin_web
from quoin_web.fastapi import AppError as SharedAppError
from quoin_web.problems import FieldError as SharedFieldError
from quoin_web.problems import ProblemPolicy, problem_payload

import app.errors as errors
import app.log_redaction as log_redaction
import app.logging_config as logging_config
import app.request_id as request_id

ROOT = Path(__file__).resolve().parents[1]
ERRORS_SOURCE = (ROOT / "app" / "errors.py").read_text(encoding="utf-8")
LOGGING_CONFIG_SOURCE = (ROOT / "app" / "logging_config.py").read_text(encoding="utf-8")
LOG_REDACTION_SOURCE = (ROOT / "app" / "log_redaction.py").read_text(encoding="utf-8")
REQUEST_ID_SOURCE = (ROOT / "app" / "request_id.py").read_text(encoding="utf-8")


def _pyproject() -> dict[str, Any]:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _lock() -> dict[str, Any]:
    return tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))


def test_quoin_web_runtime_pin_and_pypi_lock() -> None:
    dependencies = _pyproject()["project"]["dependencies"]
    quoin = [
        dependency
        for dependency in dependencies
        if dependency.lower().replace("_", "-").startswith("quoin-web")
    ]
    assert quoin == ["quoin-web[fastapi]==0.1.0"]

    lock = _lock()
    packages = [entry for entry in lock["package"] if entry["name"] == "quoin-web"]
    assert len(packages) == 1
    package = packages[0]
    assert package["version"] == "0.1.0"
    assert package["source"] == {"registry": "https://pypi.org/simple"}
    assert package["wheels"], "uv.lock carries no hashed wheel for quoin-web"
    assert package["sdist"], "uv.lock carries no hashed sdist for quoin-web"
    assert package["optional-dependencies"] == {"fastapi": [{"name": "fastapi"}]}

    dispatch = next(entry for entry in lock["package"] if entry["name"] == "dispatch")
    assert {"name": "quoin-web", "extra": ["fastapi"]} in dispatch["dependencies"]
    assert [
        requirement
        for requirement in dispatch["metadata"]["requires-dist"]
        if requirement["name"] == "quoin-web"
    ] == [{"name": "quoin-web", "extras": ["fastapi"], "specifier": "==0.1.0"}]


def test_shared_problem_symbols_are_the_package_objects() -> None:
    assert errors.FieldError is SharedFieldError
    assert issubclass(errors.AppError, SharedAppError)
    assert errors.PROBLEM_CONTENT_TYPE == "application/problem+json"
    assert errors.DEFAULT_PROBLEM_TYPE == "about:blank"
    # The OpenAPI component stays Dispatch's model, not quoin-web's differently
    # shaped ProblemDetail/ProblemFieldError models.
    assert errors.ERROR_RESPONSES[422]["model"] is errors.ErrorResponse
    assert errors.ERROR_RESPONSES["default"]["model"] is errors.ErrorResponse


def test_app_error_preserves_host_constructor_contract() -> None:
    error = errors.AppError(
        "widget_conflict",
        "The widget is busy.",
        fields={"name": ["taken"]},
    )
    assert isinstance(error, SharedAppError)
    assert error.code == "widget_conflict"
    assert error.message == "The widget is busy."
    assert error.status == 400
    assert error.title == "Widget conflict"
    assert error.fields == {"name": ["taken"]}
    assert error.client_safe is True
    assert str(error) == "The widget is busy."

    explicit = errors.AppError("widget_unavailable", "Unavailable.", 503)
    assert explicit.status == 503
    assert explicit.title == "Widget unavailable"


def test_error_response_deserializes_shared_field_errors() -> None:
    parsed = errors.ErrorResponse.model_validate(
        {
            "title": "Validation error",
            "status": 422,
            "detail": "Request validation failed.",
            "code": "validation_error",
            "errors": [{"field": "name", "code": "missing", "detail": "Field required"}],
        }
    )
    assert parsed.errors is not None
    assert isinstance(parsed.errors[0], SharedFieldError)
    assert parsed.errors[0].to_dict() == {
        "field": "name",
        "code": "missing",
        "detail": "Field required",
    }


def test_errors_module_uses_shared_helpers_without_local_duplicates() -> None:
    assert "from quoin_web.fastapi import" in ERRORS_SOURCE
    assert "from quoin_web.problems import" in ERRORS_SOURCE
    for symbol in (
        "SharedAppError",
        "shared_problem_response",
        "flatten_field_errors",
        "flatten_fields",
        "status_code",
    ):
        assert symbol in ERRORS_SOURCE, symbol
    # Shared FieldError and flattening replaced the local duplicates.
    assert "class FieldError" not in ERRORS_SOURCE
    assert "def _field_path" not in ERRORS_SOURCE
    # Host wire contracts retained at the adapter boundary.
    assert "class ErrorResponse(BaseModel)" in ERRORS_SOURCE
    assert "def _title(code: str) -> str" in ERRORS_SOURCE
    assert "class AppError(SharedAppError)" in ERRORS_SOURCE


def test_shared_problem_policy_can_reproduce_host_envelope() -> None:
    payload = problem_payload(
        status=409,
        code="widget_conflict",
        title="Widget conflict",
        detail="The widget is busy.",
        instance="/api/v1/widgets",
        request_id="corr-1",
        errors=[{"field": "name", "code": "widget_conflict", "detail": "taken"}],
        policy=ProblemPolicy(),
    )
    assert payload == {
        "type": "about:blank",
        "title": "Widget conflict",
        "status": 409,
        "detail": "The widget is busy.",
        "instance": "/api/v1/widgets",
        "code": "widget_conflict",
        "request_id": "corr-1",
        "errors": [{"field": "name", "code": "widget_conflict", "detail": "taken"}],
    }


def test_logging_delegates_to_quoin_web() -> None:
    assert "from quoin_web import" in LOGGING_CONFIG_SOURCE
    assert "JsonFormatter as _QuoinJsonFormatter" in LOGGING_CONFIG_SOURCE
    assert "configure_logging as _quoin_configure_logging" in LOGGING_CONFIG_SOURCE
    assert "uvicorn_log_config as _quoin_uvicorn_log_config" in LOGGING_CONFIG_SOURCE
    assert issubclass(logging_config.JsonFormatter, quoin_web.JsonFormatter)
    assert logging_config.RequestIdFilter is quoin_web.RequestIdFilter
    assert logging_config.request_id_var is quoin_web.request_id_var
    assert logging_config.CORE_KEYS == quoin_web.CORE_KEYS
    assert logging_config.MANAGED_LOGGERS == quoin_web.MANAGED_LOGGERS
    assert logging_config.SERVICE == "dispatch"


def test_redaction_delegates_to_quoin_web_policy() -> None:
    assert "from quoin_web import" in LOG_REDACTION_SOURCE
    assert "redact_text as _shared_redact_text" in LOG_REDACTION_SOURCE
    assert "redact_value as _shared_redact_value" in LOG_REDACTION_SOURCE
    assert "class _DispatchRedactionPolicy(RedactionPolicy)" in LOG_REDACTION_SOURCE
    assert "def _redact_quoted" not in LOG_REDACTION_SOURCE
    assert log_redaction.RESERVED is quoin_web.RESERVED
    policy = log_redaction.POLICY
    assert isinstance(policy, quoin_web.RedactionPolicy)
    assert policy.placeholder == quoin_web.DEFAULT_PLACEHOLDER == "[REDACTED]"
    assert len(policy.exemptions) == 1
    exemption = policy.exemptions[0]
    assert isinstance(exemption, quoin_web.LogExemption)
    assert exemption.logger_name == "dispatch.auth.setup"
    assert exemption.message_template == "setup_token=%s"
    assert exemption.message_prefix is None
    assert issubclass(log_redaction.RedactionFilter, quoin_web.RedactionFilter)


def test_host_redaction_policy_restores_legacy_boundaries() -> None:
    """Bump-time ratchet against the quoin-web 0.1.0 default boundaries."""
    assert quoin_web.redact_text("password=hunter2,xyz") == "password=[REDACTED],xyz"
    assert log_redaction.redact_text("password=hunter2,xyz") == "password=[REDACTED]"
    assert quoin_web.redact_text("password=O'Brien") == "password=[REDACTED]'Brien"
    assert log_redaction.redact_text("password=O'Brien") == "password=[REDACTED]"
    raw_url = "connect postgres://user:p?w@host/db"
    assert "p?w" in quoin_web.redact_text(raw_url)
    assert log_redaction.redact_text(raw_url) == "connect postgres://user:[REDACTED]@host/db"
    # Shared 0.1.0 is not idempotent on JSON-like payloads; the host mask is.
    assert quoin_web.redact_text('{"password":[REDACTED]}') == '{"password":[REDACTED]'
    assert log_redaction.redact_text('{"password":[REDACTED]}') == '{"password":[REDACTED]}'
    # Shared 0.1.0 treats quoted header keys as whole-line; the host pre-pass
    # keeps JSON delimiters and secrets redacted.
    assert (
        quoin_web.redact_text('{"Authorization": "Token abc def"}')
        == '{"Authorization": [REDACTED]'
    )
    assert (
        log_redaction.redact_text('{"Authorization": "Token abc def"}')
        == '{"Authorization": [REDACTED]}'
    )


def test_request_id_delegates_to_quoin_web_helpers() -> None:
    assert "from quoin_web import" in REQUEST_ID_SOURCE
    assert "valid_request_id as _valid_request_id" in REQUEST_ID_SOURCE
    assert "normalize_request_id as _normalize_request_id" in REQUEST_ID_SOURCE
    assert "bounded_request_id as _bounded_request_id" in REQUEST_ID_SOURCE
    assert request_id.MAX_REQUEST_ID_LENGTH == 64
    assert quoin_web.MAX_REQUEST_ID_LENGTH == 128
    assert request_id.normalize_request_id("req-123") == "req-123"
    # Shared package default uses a dashed UUID; Dispatch keeps its historical
    # 32-character lowercase hex server id via the generator hook.
    assert len(quoin_web.normalize_request_id(None)) == 36
    host_id = request_id.normalize_request_id("bad id!")
    assert len(host_id) == 32
    assert set(host_id) <= set("0123456789abcdef")


def test_errors_keep_the_host_request_id_carrier_import() -> None:
    assert "quoin_web.logging_config" not in ERRORS_SOURCE
    assert "quoin_web.request_id" not in ERRORS_SOURCE
    assert "from app.logging_config import request_id_var" in ERRORS_SOURCE
