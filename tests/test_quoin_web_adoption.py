"""Adoption contract for shared `quoin-web` problem helpers and FastAPI adapter.

Dispatch keeps its host wire contract (the OpenAPI ``ErrorResponse`` model,
code-derived titles, status map, request-id carrier, list-valued ``AppError``
fields and safe unhandled 500) and its local logging/redaction boundary; the
RFC 9457 envelope, validation flattening, status helpers and ``AppError`` base
come from the exact-pinned package.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from quoin_web.fastapi import AppError as SharedAppError
from quoin_web.problems import FieldError as SharedFieldError
from quoin_web.problems import ProblemPolicy, problem_payload

import app.errors as errors

ROOT = Path(__file__).resolve().parents[1]
ERRORS_SOURCE = (ROOT / "app" / "errors.py").read_text(encoding="utf-8")
LOGGING_CONFIG_SOURCE = (ROOT / "app" / "logging_config.py").read_text(encoding="utf-8")
LOG_REDACTION_SOURCE = (ROOT / "app" / "log_redaction.py").read_text(encoding="utf-8")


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


def test_logging_and_redaction_remain_host_owned_for_now() -> None:
    assert "quoin_web.logging_config" not in ERRORS_SOURCE
    assert "quoin_web.request_id" not in ERRORS_SOURCE
    assert "from app.logging_config import request_id_var" in ERRORS_SOURCE
    assert "quoin_web" not in LOGGING_CONFIG_SOURCE
    assert "quoin_web" not in LOG_REDACTION_SOURCE
