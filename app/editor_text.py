"""Server-side plain-text derivation from Lexical editor JSON.

The editor document is the source of truth (``*_json`` columns); the derived
text (``*_text`` columns) feeds search, previews and the inbox. The walker is
tolerant of unknown node types and missing children, but a document that is
not an object (or has no object ``root``) raises :class:`ValueError` -- callers
map that to a 422. ``None`` means "no document" and yields ``""``.
"""

from __future__ import annotations

from typing import Any

from app.errors import validation_error

# Block-level nodes each own a line; anything else is inline content.
_BLOCK_TYPES = frozenset({"root", "paragraph", "heading", "quote", "list", "listitem", "code"})


def derive_text(document: Any) -> str:
    """Return the plain text of a Lexical JSON document.

    Paragraph/heading/quote/list-item nodes become lines, nested lists are
    flattened in order, code blocks keep their internal newlines, and trailing
    blank lines are dropped. ``None`` returns ``""``; a non-object document or
    root raises :class:`ValueError`.
    """
    if document is None:
        return ""
    if not isinstance(document, dict):
        raise ValueError("editor document must be a JSON object")
    root = document.get("root")
    if not isinstance(root, dict):
        raise ValueError("editor document must have an object 'root'")

    lines: list[str] = []
    _walk(root, lines)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def derive_text_or_422(document: dict[str, object] | None, field: str) -> str:
    """Derive plain text, mapping a malformed document to a 422 AppError."""
    try:
        return derive_text(document)
    except ValueError:
        raise validation_error(
            "invalid_editor_json",
            "The editor document is invalid.",
            field,
            "Send a valid editor document with an object root.",
        ) from None


def _children(node: dict[str, Any]) -> list[dict[str, Any]]:
    children = node.get("children")
    if not isinstance(children, list):
        return []
    return [child for child in children if isinstance(child, dict)]


def _inline(node: dict[str, Any]) -> str:
    """Text of *node*'s inline descendants (block children are skipped)."""
    node_type = node.get("type")
    if node_type == "text":
        text = node.get("text")
        return text if isinstance(text, str) else ""
    if node_type == "linebreak":
        return "\n"
    parts: list[str] = []
    for child in _children(node):
        if child.get("type") in _BLOCK_TYPES:
            continue
        parts.append(_inline(child))
    return "".join(parts)


def _all_text(node: dict[str, Any]) -> str:
    """Text of every descendant, block or inline (used for code blocks)."""
    parts: list[str] = []
    text = node.get("text")
    if isinstance(text, str):
        parts.append(text)
    parts.extend(_all_text(child) for child in _children(node))
    return "".join(parts)


def _walk(node: dict[str, Any], lines: list[str]) -> None:
    node_type = node.get("type")
    children = _children(node)

    if node_type in ("paragraph", "heading", "quote"):
        lines.append(_inline(node))
        for child in children:
            if child.get("type") in _BLOCK_TYPES:
                _walk(child, lines)
        return
    if node_type == "listitem":
        inline = _inline(node)
        if inline:
            lines.append(inline)
        for child in children:
            if child.get("type") in _BLOCK_TYPES:
                _walk(child, lines)
        return
    if node_type == "code":
        lines.append(_all_text(node).rstrip("\n"))
        return
    if node_type == "list":
        for child in children:
            _walk(child, lines)
        return

    # Root and unknown containers: recurse into blocks; a leaf-ish unknown node
    # contributes its inline text as a line so nothing is silently dropped.
    if any(child.get("type") in _BLOCK_TYPES for child in children):
        for child in children:
            _walk(child, lines)
    else:
        inline = _inline(node)
        if inline:
            lines.append(inline)
