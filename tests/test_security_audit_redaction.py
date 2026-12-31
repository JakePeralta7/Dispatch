"""Security-audit redaction: no credential-shaped key or value survives."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.config import Settings
from app.csv_export import csv_cell as _csv_cell
from app.services.security_audit import _request_meta, redact_detail


def test_redact_drops_credential_keys_and_keeps_safe_scalars() -> None:
    redacted = redact_detail(
        {
            "password": "hunter2",
            "new_password": "hunter3",
            "token": "dsp_secret",
            "secret": "JBSWY3DP",
            "code": "123456",
            "code_hash": "abc",
            "recovery_codes": ["AAAAA-BBBBB"],
            "csrf": "x",
            "authorization": "Bearer x",
            "totp_secret": "JBSWY3DP",
            "method": "totp",
            "username": "alice",
            "reason": "invalid_credentials",
            "matched": True,
            "count": 3,
        }
    )
    assert redacted == {
        "method": "totp",
        "username": "alice",
        "reason": "invalid_credentials",
        "matched": True,
        "count": 3,
    }


def test_redact_truncates_text_and_drops_non_scalars() -> None:
    redacted = redact_detail(
        {
            "long": "a" * 300,
            "nested": {"password": "x"},
            "mixed": ["ok", {"deep": 1}, 2],
            "items": list(range(30)),
        }
    )
    assert redacted["long"] == "a" * 200
    assert "nested" not in redacted
    assert redacted["mixed"] == ["ok", 2]
    assert redacted["items"] == list(range(20))


def test_redact_handles_none_and_empty() -> None:
    assert redact_detail(None) == {}
    assert redact_detail({}) == {}


def test_csv_export_neutralizes_spreadsheet_formulas() -> None:
    assert _csv_cell("=cmd|' /C calc'!A0") == "'=cmd|' /C calc'!A0"
    assert _csv_cell("+1") == "'+1"
    assert _csv_cell("-1") == "'-1"
    assert _csv_cell("@SUM") == "'@SUM"
    assert _csv_cell("|cmd") == "'|cmd"
    assert _csv_cell("%SUM") == "'%SUM"
    assert _csv_cell("  =1+2") == "'  =1+2"
    assert _csv_cell("\t@SUM") == "'\t@SUM"
    assert _csv_cell("plain") == "plain"
    assert _csv_cell(None) == ""


def _fake_request(
    *,
    headers: dict[str, str] | None = None,
    request_id: object = None,
) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=Settings())),
        headers=headers or {},
        cookies={},
        client=None,
        url=SimpleNamespace(scheme="http"),
        state=SimpleNamespace(request_id=request_id),
    )


def test_request_meta_uses_bounded_audit_request_id() -> None:
    max_length_id = "v" * 64
    _, _, from_state = _request_meta(
        _fake_request(headers={"x-request-id": "ignored"}, request_id=max_length_id)
    )
    assert from_state == max_length_id

    _, _, from_header = _request_meta(_fake_request(headers={"x-request-id": "audit-id"}))
    assert from_header == "audit-id"

    for raw in ("x" * 65, "bad id!", "", None):
        headers = {} if raw is None else {"x-request-id": raw}
        _, _, rejected = _request_meta(_fake_request(headers=headers))
        assert rejected is None
