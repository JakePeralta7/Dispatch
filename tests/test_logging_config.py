"""Tests for the shared structured JSON log vocabulary (T65a).

Mirrors the Plogger T65c suite, adapted for Dispatch: the app logger is
``dispatch.api`` (its middleware access line is the in-request probe),
the capture handler attaches to the real logger so the bound
``request_id`` is stamped by the same filters production uses, and
redaction expectations follow the dispatch-mcp ``safe_message`` patterns
the app filter adapts.
"""

from __future__ import annotations

import io
import json
import logging
import logging.config
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from quoin_web import JsonFormatter as SharedJsonFormatter
from quoin_web import RedactionFilter as SharedRedactionFilter

from app import __version__
from app.log_redaction import POLICY
from app.logging_config import (
    MANAGED_LOGGERS,
    SERVICE,
    JsonFormatter,
    RedactionFilter,
    RequestIdFilter,
    configure_logging,
    redact_text,
    request_id_var,
    uvicorn_log_config,
)

SHARED_FIELDS = {"timestamp", "level", "logger", "service", "version", "message"}
RFC3339_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def _record(
    *,
    name: str = "dispatch.test",
    level: int = logging.INFO,
    msg: str = "hello",
    args: tuple[object, ...] = (),
    created: float = 1700000000.123,
    exc_info: Any = None,
    stack_info: str | None = None,
) -> logging.LogRecord:
    record = logging.LogRecord(
        name=name,
        level=level,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=args,
        exc_info=exc_info,
        sinfo=stack_info,
    )
    record.created = created
    return record


@contextmanager
def _captured(logger_name: str) -> Iterator[io.StringIO]:
    """Capture one logger's emitted JSON lines through the real filters."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestIdFilter())
    handler.addFilter(RedactionFilter())
    logger = logging.getLogger(logger_name)
    old_level, old_propagate = logger.level, logger.propagate
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)
    try:
        yield stream
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.propagate = old_propagate


def _payloads(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


def test_json_formatter_emits_shared_field_set() -> None:
    payload = json.loads(JsonFormatter().format(_record(msg="hello %s", args=("world",))))

    assert set(payload) == SHARED_FIELDS
    assert list(payload) == [
        "timestamp",
        "level",
        "logger",
        "service",
        "version",
        "message",
    ]
    assert payload["level"] == "INFO"
    assert payload["logger"] == "dispatch.test"
    assert payload["service"] == "dispatch"
    assert payload["service"] == SERVICE
    assert payload["version"] == __version__
    assert payload["message"] == "hello world"


def test_timestamp_is_rfc3339_utc_on_known_epochs() -> None:
    formatter = JsonFormatter()

    created = datetime(2026, 12, 15, 1, 2, 3, 456000, tzinfo=UTC).timestamp()
    timestamp = json.loads(formatter.format(_record(created=created)))["timestamp"]
    assert timestamp == "2026-12-15T01:02:03.456Z"
    assert RFC3339_UTC.fullmatch(timestamp)
    parsed = datetime.fromisoformat(timestamp)
    assert parsed.tzinfo == UTC
    assert parsed == datetime(2026, 12, 15, 1, 2, 3, 456000, tzinfo=UTC)

    epoch = json.loads(formatter.format(_record(created=0.0)))["timestamp"]
    assert epoch == "1970-01-01T00:00:00.000Z"
    assert RFC3339_UTC.fullmatch(epoch)


def test_request_id_present_only_when_bound() -> None:
    formatter = JsonFormatter()
    request_id_filter = RequestIdFilter()

    token = request_id_var.set("corr-456")
    try:
        record = _record()
        assert request_id_filter.filter(record) is True
        inside = json.loads(formatter.format(record))
    finally:
        request_id_var.reset(token)

    assert inside["request_id"] == "corr-456"
    assert set(inside) == SHARED_FIELDS | {"request_id"}

    outside_record = _record()
    assert request_id_filter.filter(outside_record) is True
    outside = json.loads(formatter.format(outside_record))
    assert "request_id" not in outside
    assert set(outside) == SHARED_FIELDS


def test_extras_exception_and_stack_are_preserved() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = _record(
            level=logging.ERROR,
            exc_info=sys.exc_info(),
            stack_info="Stack (most recent call last):\n  <stack frame>",
        )
    record.event_id = "evt-1"
    payload = json.loads(JsonFormatter().format(record))

    assert payload["level"] == "ERROR"
    assert payload["event_id"] == "evt-1"
    assert "Traceback (most recent call last)" in payload["exception"]
    assert "ValueError: boom" in payload["exception"]
    assert payload["stack"] == "Stack (most recent call last):\n  <stack frame>"
    assert set(payload) == SHARED_FIELDS | {"event_id", "exception", "stack"}


def test_extra_fields_from_real_logger_call_are_preserved() -> None:
    # The errors.py call shape: logger.exception(..., extra={"path": ...}).
    with _captured("dispatch.test") as stream:
        logging.getLogger("dispatch.test").info("handled", extra={"path": "/api/v1/healthz"})
    (payload,) = _payloads(stream)
    assert payload["path"] == "/api/v1/healthz"
    assert set(payload) == SHARED_FIELDS | {"path"}


def test_core_keys_cannot_be_overwritten_by_extra() -> None:
    with _captured("dispatch.test") as stream:
        logging.getLogger("dispatch.test").info(
            "probe",
            extra={
                "service": "evil",
                "version": "0.0.0",
                "timestamp": "1970-01-01T00:00:00Z",
                "level": "BOGUS",
                "logger": "bogus.logger",
                "request_id": "spoofed-outside-request",
            },
        )
    (payload,) = _payloads(stream)
    assert "request_id" not in payload
    assert payload["service"] == "dispatch"
    assert payload["version"] == __version__
    assert payload["level"] == "INFO"
    assert payload["logger"] == "dispatch.test"
    assert RFC3339_UTC.fullmatch(payload["timestamp"])
    assert payload["timestamp"] != "1970-01-01T00:00:00Z"


async def test_request_id_present_in_real_request_absent_outside(
    client: httpx.AsyncClient,
) -> None:
    with _captured("dispatch.api") as stream:
        logging.getLogger("dispatch.api").info("outside-request probe")
        response = await client.get("/api/v1/healthz", headers={"X-Request-ID": "corr-req-123"})
    assert response.status_code == 200

    payloads = _payloads(stream)
    outside = [p for p in payloads if p["message"] == "outside-request probe"]
    assert outside and "request_id" not in outside[-1]

    in_request = [p for p in payloads if p["message"].startswith("GET /api/v1/healthz")]
    assert in_request
    assert in_request[-1]["request_id"] == "corr-req-123"
    assert in_request[-1]["service"] == "dispatch"
    assert RFC3339_UTC.fullmatch(in_request[-1]["timestamp"])


def test_redaction_covers_message_extras_exception_and_urls() -> None:
    logger = logging.getLogger("dispatch.test")
    with _captured("dispatch.test") as stream:
        logger.info("login failed password=planted-secret-1 for user alice")
        logger.info(
            "plain",
            extra={
                "api_key": "planted-secret-2",
                "note": "token=planted-secret-3 for user alice",
            },
        )
        logger.info("postgres://dispatch:planted-secret-6@db:5432/dispatch_test refused")
        try:
            raise ValueError("db password=planted-secret-4 refused")
        except ValueError:
            logger.exception("boom Bearer planted-secret-5")
        logger.info("auth header: Authorization=planted-secret-7 done")

    output = stream.getvalue()
    for planted in (
        "planted-secret-1",
        "planted-secret-2",
        "planted-secret-3",
        "planted-secret-4",
        "planted-secret-5",
        "planted-secret-6",
        "planted-secret-7",
    ):
        assert planted not in output
    assert "[REDACTED]" in output
    # Non-secret text survives intact.
    assert "login failed" in output
    assert "user alice" in output
    payloads = _payloads(stream)
    exception_payload = next(p for p in payloads if "exception" in p)
    assert "Traceback (most recent call last)" in exception_payload["exception"]
    assert "Bearer [REDACTED]" in exception_payload["message"]
    note_payload = next(p for p in payloads if p["message"] == "plain")
    assert note_payload["api_key"] == "[REDACTED]"
    assert note_payload["note"] == "token=[REDACTED] for user alice"


def test_redact_text_quoted_and_url_patterns() -> None:
    assert redact_text("connect postgres://user:hunter2@db/app") == (
        "connect postgres://user:[REDACTED]@db/app"
    )
    assert "hunter2" not in redact_text('value "my token is hunter2" end')
    assert redact_text("short 'identifier' stays") == "short 'identifier' stays"


def test_setup_token_exemption_is_scoped_to_the_bootstrap_emission() -> None:
    # Scoped exemption: ONLY the real bootstrap emission (logger
    # dispatch.auth.setup + exact template "setup_token=%s", the single
    # call site in app/auth/setup.py) survives redaction, because the
    # operator retrieves the first-run token by grepping the logs
    # (docs/deployment.md) and the token rotates per boot / dies at setup completion.
    with _captured("dispatch.auth.setup") as stream:
        logging.getLogger("dispatch.auth.setup").info("setup_token=%s", "tok-bootstrap-1")
    assert "setup_token=tok-bootstrap-1" in stream.getvalue()

    # Same template from any other logger: redacts (no *_token= gap).
    with _captured("dispatch.test") as stream:
        logging.getLogger("dispatch.test").info("setup_token=%s", "tok-bootstrap-1")
    assert "tok-bootstrap-1" not in stream.getvalue()
    assert "setup_token=[REDACTED]" in stream.getvalue()

    # Bootstrap logger but a different template riding other_token=: both go.
    with _captured("dispatch.auth.setup") as stream:
        logging.getLogger("dispatch.auth.setup").info(
            "setup_token=%s other_token=%s", "tok1", "tok2"
        )
    output = stream.getvalue()
    assert "tok1" not in output
    assert "tok2" not in output
    assert "other_token=[REDACTED]" in output


def test_json_formatter_defaults_to_dispatch_redaction_policy() -> None:
    bootstrap = _record(
        name="dispatch.auth.setup",
        msg="setup_token=%s",
        args=("tok-bootstrap-1",),
    )
    payload = json.loads(JsonFormatter().format(bootstrap))
    assert payload["message"] == "setup_token=tok-bootstrap-1"

    other = _record(msg="setup_token=%s", args=("tok-bootstrap-1",))
    redacted = json.loads(JsonFormatter().format(other))
    assert redacted["message"] == "setup_token=[REDACTED]"


def test_setup_token_exemption_keeps_token_but_redacts_exception_and_stack() -> None:
    try:
        raise ValueError("db password=planted-exc-secret refused")
    except ValueError:
        record = _record(
            name="dispatch.auth.setup",
            level=logging.ERROR,
            msg="setup_token=%s",
            args=("tok-bootstrap-1",),
            exc_info=sys.exc_info(),
            stack_info="Stack (most recent call last):\n  token=planted-stack-secret",
        )
    assert RedactionFilter().filter(record) is True
    output = JsonFormatter().format(record)
    assert "tok-bootstrap-1" in output
    assert "planted-exc-secret" not in output
    assert "planted-stack-secret" not in output
    payload = json.loads(output)
    assert payload["message"] == "setup_token=tok-bootstrap-1"
    assert "password=[REDACTED]" in payload["exception"]
    assert "token=[REDACTED]" in payload["stack"]


def test_setup_token_exemption_keeps_only_the_token_field() -> None:
    # The shared exemption protects the token argument only: trailing text
    # and extras on the same record still go through the redaction policy.
    with _captured("dispatch.auth.setup") as stream:
        logging.getLogger("dispatch.auth.setup").info(
            "setup_token=%s",
            "tok-bootstrap-1 token=leaked",
            extra={"api_key": "planted-secret"},
        )
    (payload,) = _payloads(stream)
    assert payload["message"] == "setup_token=tok-bootstrap-1 token=[REDACTED]"
    assert payload["api_key"] == "[REDACTED]"
    assert "leaked" not in stream.getvalue()
    assert "planted-secret" not in stream.getvalue()


def test_redact_text_broadened_sensitive_keys() -> None:
    # Word-char-prefixed keys and session/cookie/csrf shapes redact;
    # ordinary non-secret key=value text and URLs are untouched.
    for text, secret in [
        ("my_token=supersecretvalue", "supersecretvalue"),
        ("session_token=abc123secret", "abc123secret"),
        ("dispatch_session=xyzsecret", "xyzsecret"),
        ("Cookie: dispatch_session=xyzsecret", "xyzsecret"),
        ("csrf=csrfsecret1", "csrfsecret1"),
        ("setup_token=tok1 other_token=tok2", "tok1"),
        ("setup_token=tok1 other_token=tok2", "tok2"),
    ]:
        assert secret not in redact_text(text), text
    assert redact_text("setup_token=tok1 other_token=tok2") == (
        "setup_token=[REDACTED] other_token=[REDACTED]"
    )
    assert redact_text("user=alice region=eu-west") == "user=alice region=eu-west"
    assert redact_text("GET /api/v1/healthz -> 200 (1.2ms)") == (
        "GET /api/v1/healthz -> 200 (1.2ms)"
    )
    assert redact_text("connect postgres://user:hunter2@db/app") == (
        "connect postgres://user:[REDACTED]@db/app"
    )


def test_configure_logging_is_idempotent_and_keeps_other_handlers() -> None:
    root = logging.getLogger()
    sentinel = logging.StreamHandler(io.StringIO())
    root.addHandler(sentinel)
    try:
        configure_logging("INFO")
        configure_logging("DEBUG")
        json_handlers = [h for h in root.handlers if isinstance(h.formatter, SharedJsonFormatter)]
        assert len(json_handlers) == 1
        assert sentinel in root.handlers
    finally:
        root.removeHandler(sentinel)
        configure_logging("INFO")


def test_configure_logging_writes_json_lines(
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging("INFO")
    with caplog.at_level(logging.INFO, logger="dispatch.test"):
        logging.getLogger("dispatch.test").info("configured line", extra={"k": 1})
    records = [r for r in caplog.records if r.getMessage() == "configured line"]
    assert records
    payload = json.loads(JsonFormatter().format(records[-1]))
    assert payload["message"] == "configured line"
    assert payload["k"] == 1
    assert set(payload) == SHARED_FIELDS | {"k"}


def test_json_formatter_service_and_version_are_parameters() -> None:
    payload = json.loads(JsonFormatter(service="other-service", version="9.9.9").format(_record()))

    assert payload["service"] == "other-service"
    assert payload["version"] == "9.9.9"
    # Uvicorn's Config may inject use_colors into formatter dicts; tolerated.
    assert isinstance(JsonFormatter(use_colors=None), JsonFormatter)


def test_non_json_extra_is_redacted_before_serialization() -> None:
    class Secretish:
        def __str__(self) -> str:
            return "password=hunter2"

    record = _record()
    record.__dict__["detail"] = Secretish()
    payload = json.loads(JsonFormatter().format(record))
    assert payload["detail"] == "password=[REDACTED]"
    assert "hunter2" not in json.dumps(payload)


def test_json_messages_and_extras_survive_filter_plus_formatter() -> None:
    # Production runs RedactionFilter then JsonFormatter; the host policy
    # must be idempotent so JSON-like values keep closing braces and leak no
    # secrets.
    with _captured("dispatch.test") as stream:
        logger = logging.getLogger("dispatch.test")
        logger.info('{"password":"hunter2"}')
        logger.info(
            "json-extra",
            extra={
                "payload": '{"password":"hunter2"}',
                "nested": {"api_key": "planted-secret"},
            },
        )
    lines = stream.getvalue().splitlines()
    assert len(lines) == 2
    message_payload = json.loads(lines[0])
    assert message_payload["message"] == '{"password":[REDACTED]}'
    assert "hunter2" not in lines[0]
    extra_payload = json.loads(lines[1])
    assert extra_payload["payload"] == '{"password":[REDACTED]}'
    assert extra_payload["nested"] == {"api_key": "[REDACTED]"}
    assert "planted-secret" not in lines[1]


def test_json_header_messages_survive_filter_plus_formatter() -> None:
    with _captured("dispatch.test") as stream:
        logger = logging.getLogger("dispatch.test")
        logger.info('{"Authorization": "Token abc def"}')
        logger.info('{"Cookie": "session=abc; other=def"}')
        logger.info('{"X-API-Key": "abc123"}')
        logger.info('{"Authorization": Bearer abc def}')
        logger.info('{"Authorization": Basic dXNlcjpwYXNz}')
        logger.info('{"Authorization": abc,def}')
        logger.info('{"Authorization": "abc"def}')
        logger.info('{"Authorization": abc]SECRET}')
        logger.info('{"Authorization": Bearer abc[1]SECRET}')
        logger.info('{"Authorization": "abc"]SECRET}')
        logger.info('{"Cookie": a=[1]; b=secret}')
        logger.info(
            "json-header-extra",
            extra={"payload": '{"X-API-Key": "abc123"}'},
        )
    lines = stream.getvalue().splitlines()
    assert len(lines) == 12
    assert [json.loads(line)["message"] for line in lines[:11]] == [
        '{"Authorization": [REDACTED]}',
        '{"Cookie": [REDACTED]}',
        '{"X-API-Key": [REDACTED]}',
        '{"Authorization": [REDACTED]}',
        '{"Authorization": [REDACTED]}',
        '{"Authorization": [REDACTED]}',
        '{"Authorization": [REDACTED]}',
        '{"Authorization": [REDACTED]}',
        '{"Authorization": [REDACTED]}',
        '{"Authorization": [REDACTED]}',
        '{"Cookie": [REDACTED]}',
    ]
    assert json.loads(lines[11])["payload"] == '{"X-API-Key": [REDACTED]}'
    output = stream.getvalue()
    for secret in (
        "Token abc def",
        "Bearer abc def",
        "dXNlcjpwYXNz",
        "abc,def",
        "abc]SECRET",
        "abc[1]SECRET",
        "a=[1]; b=secret",
        "session=abc",
        "other=def",
        "abc123",
    ):
        assert secret not in output


async def test_invalid_request_id_is_replaced_in_header_and_logs(
    client: httpx.AsyncClient,
) -> None:
    with _captured("dispatch.api") as stream:
        response = await client.get("/api/v1/healthz", headers={"X-Request-ID": "bad id!"})
    request_id = response.headers["X-Request-ID"]
    assert request_id != "bad id!"
    assert len(request_id) == 32
    assert all(character in "0123456789abcdef" for character in request_id)
    payloads = _payloads(stream)
    in_request = [p for p in payloads if p["message"].startswith("GET /api/v1/healthz")]
    assert in_request
    assert in_request[-1]["request_id"] == request_id


async def test_padded_and_max_length_request_ids_are_trimmed_and_echoed(
    client: httpx.AsyncClient,
) -> None:
    with _captured("dispatch.api") as stream:
        padded = await client.get("/api/v1/healthz", headers={"X-Request-ID": "  padded-id  "})
        valid_long = "v" * 64
        long_response = await client.get("/api/v1/healthz", headers={"X-Request-ID": valid_long})
    assert padded.headers["X-Request-ID"] == "padded-id"
    assert long_response.headers["X-Request-ID"] == valid_long
    payloads = _payloads(stream)
    in_request = [p for p in payloads if p["message"].startswith("GET /api/v1/healthz")]
    assert [p["request_id"] for p in in_request[-2:]] == ["padded-id", valid_long]


def test_golden_log_line_is_unchanged() -> None:
    created = datetime(2026, 12, 15, 1, 2, 3, 456000, tzinfo=UTC).timestamp()
    record = _record(msg="wrote 3 rows", created=created)
    record.sink = "postgres"
    record.count = 3
    expected = {
        "timestamp": "2026-12-15T01:02:03.456Z",
        "level": "INFO",
        "logger": "dispatch.test",
        "service": "dispatch",
        "version": __version__,
        "message": "wrote 3 rows",
        "sink": "postgres",
        "count": 3,
    }

    line = JsonFormatter().format(record)

    assert json.loads(line) == expected
    assert line == json.dumps(expected, ensure_ascii=False, default=str)


def test_configure_logging_applies_level_to_uvicorn_and_noisy_loggers() -> None:
    names = ("", *MANAGED_LOGGERS, "dispatch.noisy", "dispatch.numeric")
    saved = {name: logging.getLogger(name).level for name in names}
    try:
        configure_logging(
            "DEBUG",
            noisy_loggers={"dispatch.noisy": "ERROR", "dispatch.numeric": logging.WARNING},
        )
        for name in ("", *MANAGED_LOGGERS):
            assert logging.getLogger(name).level == logging.DEBUG, name
        assert logging.getLogger("dispatch.noisy").level == logging.ERROR
        assert logging.getLogger("dispatch.numeric").level == logging.WARNING
    finally:
        for name, level in saved.items():
            logging.getLogger(name).setLevel(level)


def test_uvicorn_log_config_dictconfig_installs_json_handlers() -> None:
    saved = {
        name: (
            list(logging.getLogger(name).handlers),
            list(logging.getLogger(name).filters),
            logging.getLogger(name).level,
            logging.getLogger(name).propagate,
        )
        for name in MANAGED_LOGGERS
    }
    try:
        logging.config.dictConfig(uvicorn_log_config("DEBUG"))
        for name in MANAGED_LOGGERS:
            for handler in logging.getLogger(name).handlers:
                assert isinstance(handler.formatter, SharedJsonFormatter)
                assert any(isinstance(item, RequestIdFilter) for item in handler.filters)
                redaction_filters = [
                    item for item in handler.filters if isinstance(item, SharedRedactionFilter)
                ]
                assert redaction_filters
                assert all(item._policy is POLICY for item in redaction_filters)
        assert logging.getLogger("uvicorn.access").handlers
        assert logging.getLogger("uvicorn").level == logging.DEBUG
    finally:
        for name, (handlers, filters, level, propagate) in saved.items():
            logger = logging.getLogger(name)
            logger.handlers = handlers
            logger.filters = filters
            logger.setLevel(level)
            logger.propagate = propagate
