"""Multipart encoding for the project import endpoint."""

from __future__ import annotations

import pytest

from dispatch_mcp.multipart import FilePart, encode_multipart, multipart_boundary


class TestEncodeMultipart:
    def test_fields_and_file_are_encoded_with_a_pinned_boundary(self):
        body = encode_multipart(
            {"workspace_id": "7", "dry_run": "true"},
            [
                FilePart(
                    field="file",
                    filename="export.json",
                    content=b'{"format_version":"1.0.0"}',
                    content_type="application/json",
                )
            ],
            boundary="BOUNDARY",
        )
        assert body == (
            b"--BOUNDARY\r\n"
            b'Content-Disposition: form-data; name="workspace_id"\r\n'
            b"\r\n"
            b"7\r\n"
            b"--BOUNDARY\r\n"
            b'Content-Disposition: form-data; name="dry_run"\r\n'
            b"\r\n"
            b"true\r\n"
            b"--BOUNDARY\r\n"
            b'Content-Disposition: form-data; name="file"; filename="export.json"\r\n'
            b"Content-Type: application/json\r\n"
            b"\r\n"
            b'{"format_version":"1.0.0"}\r\n'
            b"--BOUNDARY--\r\n"
        )

    def test_default_boundary_is_random_hex_and_closes_the_body(self):
        first = encode_multipart({"a": "1"})
        second = encode_multipart({"a": "1"})
        boundary = first.split(b"\r\n", 1)[0][2:]
        assert boundary
        assert boundary.isalnum()
        assert first.endswith(b"--" + boundary + b"--\r\n")
        assert second.split(b"\r\n", 1)[0][2:] != boundary

    def test_names_and_filenames_are_quoted(self):
        body = encode_multipart(
            {'na"me': "v"},
            [FilePart('fi"eld', 'a"b\\c.json', b"x")],
            boundary="B",
        )
        assert b'name="na\\"me"' in body
        assert b'filename="a\\"b\\\\c.json"' in body

    @pytest.mark.parametrize(
        "boundary",
        ["", "a\r\nb", "\u00e9", 'a"b', "x" * 71, "trailing-space "],
    )
    def test_invalid_boundaries_are_rejected(self, boundary):
        with pytest.raises(ValueError, match="boundary"):
            encode_multipart({}, boundary=boundary)

    @pytest.mark.parametrize(
        "boundary",
        ["B", "abc-123", "odd--", "a b", "x" * 70, "a'()+_,-./:=?"],
    )
    def test_accepted_boundaries_are_detectable(self, boundary):
        # encode_multipart and multipart_boundary share one RFC 2046 check, so
        # whatever the encoder accepts must round-trip through detection.
        assert multipart_boundary(encode_multipart({"a": "1"}, boundary=boundary)) == boundary

    def test_empty_body_is_just_the_closing_marker(self):
        assert encode_multipart(boundary="B") == b"--B--\r\n"

    def test_empty_file_content_is_encoded_as_an_empty_part(self):
        body = encode_multipart(
            {},
            [FilePart("file", "empty.json", b"", "application/json")],
            boundary="B",
        )
        assert body == (
            b"--B\r\n"
            b'Content-Disposition: form-data; name="file"; filename="empty.json"\r\n'
            b"Content-Type: application/json\r\n"
            b"\r\n"
            b"\r\n"
            b"--B--\r\n"
        )

    def test_utf8_content_is_sent_verbatim(self):
        content = '{"name":"Café ☕"}'.encode()
        body = encode_multipart(
            {},
            [FilePart("file", "export.json", content, "application/json")],
            boundary="B",
        )
        assert content in body
        assert b"Caf\xc3\xa9 \xe2\x98\x95" in body

    def test_binary_content_starting_with_dashes_is_not_rewritten(self):
        content = b"--binary\x00\xff\r\npayload"
        body = encode_multipart(
            {},
            [FilePart("file", "blob.bin", content, "application/octet-stream")],
            boundary="B",
        )
        assert content + b"\r\n" in body

    @pytest.mark.parametrize(
        ("name", "filename", "content_type"),
        [
            ("na\rme", "f.json", "application/json"),
            ("name", "f\n.json", "application/json"),
            ("name", "f.json", "application/json\r\nX-Injected: 1"),
            ("name", "f.json", "application/json\0"),
        ],
    )
    def test_header_values_with_control_characters_are_rejected(
        self, name: str, filename: str, content_type: str
    ):
        with pytest.raises(ValueError, match="must not contain"):
            encode_multipart({name: "v"}, [FilePart("file", filename, b"x", content_type)])


class TestMultipartBoundary:
    def test_complete_body_returns_its_boundary(self):
        body = encode_multipart({"a": "1"}, boundary="abc-123")
        assert multipart_boundary(body) == "abc-123"

    def test_closing_marker_only_returns_the_real_boundary(self):
        assert multipart_boundary(b"--B--\r\n") == "B"

    def test_boundary_ending_with_dashes_is_detected(self):
        body = encode_multipart({"a": "1"}, boundary="odd--")
        assert multipart_boundary(body) == "odd--"

    @pytest.mark.parametrize(
        "body",
        [
            b"",
            b"{}",
            b'{"items": []}',
            b"--",
            b"--no-crlf",
            b"--B\r\nnot closed",
            b"--B\r\n\r\nx\r\n--C--\r\n",
            b"--B\r\n\r\nx\r\n--B-",
            b"--bad\x00boundary\r\n\r\n--bad\x00boundary--\r\n",
            b"--B--\r\nextra",
        ],
    )
    def test_non_multipart_or_malformed_bodies_return_none(self, body: bytes):
        assert multipart_boundary(body) is None
