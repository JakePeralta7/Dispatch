"""Multipart encoding for the project import endpoint."""

from __future__ import annotations

import pytest

from dispatch_mcp.multipart import FilePart, encode_multipart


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

    @pytest.mark.parametrize("boundary", ["", "a\r\nb", "\u00e9"])
    def test_invalid_boundaries_are_rejected(self, boundary):
        with pytest.raises(ValueError, match="boundary"):
            encode_multipart({}, boundary=boundary)

    def test_empty_body_is_just_the_closing_marker(self):
        assert encode_multipart(boundary="B") == b"--B--\r\n"
