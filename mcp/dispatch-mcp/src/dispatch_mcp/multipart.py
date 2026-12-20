"""Minimal multipart/form-data encoding for the project import endpoint.

The shared client sends JSON bodies everywhere else; Dispatch's project import
is the one multipart endpoint the MCP wraps. This module is deliberately
dependency-free and deterministic: callers may pass a boundary (tests pin
one), otherwise a random UUID hex boundary is used. The matching Content-Type
header is derived from the encoded body by :class:`dispatch_mcp.plugins.MultipartContentType`,
so the shared client's request signatures stay unchanged.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

__all__ = ["FilePart", "encode_multipart"]

_CRLF = b"\r\n"


@dataclass(frozen=True, slots=True)
class FilePart:
    """One file part of a multipart body."""

    field: str
    filename: str
    content: bytes
    content_type: str = "application/octet-stream"


def _quote(value: str) -> str:
    """Escape a field name or filename for a Content-Disposition header."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def encode_multipart(
    fields: Mapping[str, str] | None = None,
    files: Sequence[FilePart] = (),
    *,
    boundary: str | None = None,
) -> bytes:
    """Encode form fields and files as a multipart/form-data body.

    Field values are sent as text; file parts carry their filename and
    content type. The boundary must be a non-empty ASCII single-line string.
    """
    if boundary is None:
        boundary = uuid.uuid4().hex
    if not boundary or not boundary.isascii() or any(character in boundary for character in "\r\n"):
        raise ValueError("boundary must be a non-empty ASCII single-line string")
    marker = f"--{boundary}".encode("ascii")
    chunks: list[bytes] = []
    for name, value in (fields or {}).items():
        chunks.append(marker + _CRLF)
        chunks.append(f'Content-Disposition: form-data; name="{_quote(name)}"'.encode() + _CRLF)
        chunks.append(_CRLF)
        chunks.append(str(value).encode("utf-8") + _CRLF)
    for part in files:
        chunks.append(marker + _CRLF)
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{_quote(part.field)}"; '
                f'filename="{_quote(part.filename)}"'
            ).encode()
            + _CRLF
        )
        chunks.append(f"Content-Type: {part.content_type}".encode() + _CRLF)
        chunks.append(_CRLF)
        chunks.append(part.content + _CRLF)
    chunks.append(marker + b"--" + _CRLF)
    return b"".join(chunks)
