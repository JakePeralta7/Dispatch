"""Request-id helper contract delegated to the shared ``quoin-web`` helpers."""

from __future__ import annotations

import quoin_web

from app.request_id import (
    MAX_REQUEST_ID_LENGTH,
    bounded_request_id,
    normalize_request_id,
    valid_request_id,
)

HEX = set("0123456789abcdef")


def test_helper_contract() -> None:
    assert MAX_REQUEST_ID_LENGTH == 64
    assert quoin_web.MAX_REQUEST_ID_LENGTH == 128
    assert normalize_request_id("req-123") == "req-123"
    assert normalize_request_id("  padded  ") == "padded"
    assert normalize_request_id("a" * MAX_REQUEST_ID_LENGTH) == "a" * MAX_REQUEST_ID_LENGTH

    assert valid_request_id("corr.req:123")
    assert valid_request_id("UPPER_123")
    for invalid in ("", ".leading", "bad id", "a/b", "a" * 65, "snowman-\u2603", "req\nid"):
        assert not valid_request_id(invalid), invalid
    assert not valid_request_id(None)
    assert not valid_request_id(42)

    server_id = normalize_request_id("a" * (MAX_REQUEST_ID_LENGTH + 1))
    assert len(server_id) == 32
    assert set(server_id) <= HEX
    # Fresh ids never repeat; the historical 32-char hex shape is preserved.
    assert normalize_request_id(None) != normalize_request_id(None)

    assert bounded_request_id("ok-id_1") == "ok-id_1"
    assert bounded_request_id("v" * 64) == "v" * 64
    assert bounded_request_id("x" * 65) is None
    assert bounded_request_id("bad id") is None
    assert bounded_request_id(None) is None
