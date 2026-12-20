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

__all__ = ["FilePart", "encode_multipart", "multipart_boundary"]

_CRLF = b"\r\n"
_CONTROL_CHARS = ("\r", "\n", "\0")
_MULTIPART_PREFIX = b"--"
_MAX_BOUNDARY_LENGTH = 70
# RFC 2046 bchars: the characters allowed in a boundary parameter.
_BOUNDARY_CHARS = frozenset(
    b"0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'()+_,-./:=? "
)


@dataclass(frozen=True, slots=True)
class FilePart:
    """One file part of a multipart body."""

    field: str
    filename: str
    content: bytes
    content_type: str = "application/octet-stream"


def _has_control_characters(value: str) -> bool:
    """True when ``value`` could break out of a header line."""
    return any(character in value for character in _CONTROL_CHARS)


def _quote(value: str) -> str:
    """Escape a field name or filename for a Content-Disposition header."""
    if _has_control_characters(value):
        raise ValueError("multipart field names and filenames must not contain CR, LF or NUL")
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _valid_boundary(boundary: bytes) -> bool:
    """RFC 2046 boundary: 1-70 bchars, no trailing space."""
    return (
        0 < len(boundary) <= _MAX_BOUNDARY_LENGTH
        and boundary[-1:] != b" "
        and all(character in _BOUNDARY_CHARS for character in boundary)
    )


def multipart_boundary(body: bytes) -> str | None:
    """Return the boundary of a complete multipart body, else ``None``.

    Detection follows the multipart grammar instead of a ``--`` prefix guess:
    the first line must be an opening delimiter and the body must end with the
    matching closing delimiter. Ordinary JSON and arbitrary bytes that merely
    start with ``--`` therefore stay non-multipart.
    """
    if not body.startswith(_MULTIPART_PREFIX):
        return None
    first_line, separator, _ = body.partition(_CRLF)
    if not separator:
        return None
    raw = first_line[len(_MULTIPART_PREFIX) :]
    candidates = (
        (raw, raw[: -len(_MULTIPART_PREFIX)]) if raw.endswith(_MULTIPART_PREFIX) else (raw,)
    )
    for boundary in candidates:
        if not _valid_boundary(boundary):
            continue
        closing = _MULTIPART_PREFIX + boundary + _MULTIPART_PREFIX
        if body.endswith((closing + _CRLF, closing)):
            return boundary.decode("ascii")
    return None


def encode_multipart(
    fields: Mapping[str, str] | None = None,
    files: Sequence[FilePart] = (),
    *,
    boundary: str | None = None,
) -> bytes:
    """Encode form fields and files as a multipart/form-data body.

    Field values are sent as text; file parts carry their filename and
    content type. The boundary must be a non-empty ASCII RFC 2046 boundary
    (at most 70 characters, no trailing space) so multipart_boundary can
    detect the body again.
    """
    if boundary is None:
        boundary = uuid.uuid4().hex
    if not boundary.isascii() or not _valid_boundary(boundary.encode("ascii")):
        raise ValueError(
            "boundary must be a non-empty ASCII RFC 2046 boundary "
            "(at most 70 characters, no trailing space)"
        )
    marker = f"--{boundary}".encode("ascii")
    chunks: list[bytes] = []
    for name, value in (fields or {}).items():
        chunks.append(marker + _CRLF)
        chunks.append(f'Content-Disposition: form-data; name="{_quote(name)}"'.encode() + _CRLF)
        chunks.append(_CRLF)
        chunks.append(str(value).encode("utf-8") + _CRLF)
    for part in files:
        if _has_control_characters(part.content_type):
            raise ValueError("multipart content type must not contain CR, LF or NUL")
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
