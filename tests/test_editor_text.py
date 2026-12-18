from __future__ import annotations

from typing import Any

import pytest

from app.editor_text import derive_text, derive_text_or_422
from app.errors import AppError


def _doc(*children: dict[str, Any]) -> dict[str, Any]:
    return {
        "root": {
            "type": "root",
            "children": list(children),
            "direction": None,
            "format": "",
            "indent": 0,
            "version": 1,
        }
    }


def _paragraph(*children: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "children": list(children), "version": 1}


def _text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value, "detail": 0, "format": 0, "mode": "normal"}


def test_empty_editor_returns_empty_string() -> None:
    assert derive_text(_doc(_paragraph())) == ""
    assert derive_text(_doc()) == ""
    assert derive_text(None) == ""


def test_paragraphs_become_lines() -> None:
    document = _doc(_paragraph(_text("First")), _paragraph(_text("Second")))
    assert derive_text(document) == "First\nSecond"


def test_inline_containers_and_linebreaks() -> None:
    document = _doc(
        _paragraph(
            _text("before "),
            {"type": "link", "children": [_text("linked")], "url": "https://example.invalid"},
            {"type": "linebreak"},
            _text("after"),
        )
    )
    assert derive_text(document) == "before linked\nafter"


def test_nested_lists_flatten_in_order() -> None:
    document = _doc(
        {
            "type": "list",
            "listType": "bullet",
            "children": [
                {"type": "listitem", "children": [_text("one")]},
                {
                    "type": "listitem",
                    "children": [
                        _text("two"),
                        {
                            "type": "list",
                            "listType": "bullet",
                            "children": [{"type": "listitem", "children": [_text("nested")]}],
                        },
                    ],
                },
            ],
        }
    )
    assert derive_text(document) == "one\ntwo\nnested"


def test_code_block_keeps_internal_newlines() -> None:
    document = _doc(
        {
            "type": "code",
            "language": "python",
            "children": [
                {"type": "code-highlight", "text": "x = 1\ny = 2\n"},
            ],
        }
    )
    assert derive_text(document) == "x = 1\ny = 2"


def test_blank_lines_inside_are_kept_but_trailing_are_trimmed() -> None:
    document = _doc(
        _paragraph(_text("a")),
        _paragraph(),
        _paragraph(_text("b")),
        _paragraph(),
    )
    assert derive_text(document) == "a\n\nb"


def test_unknown_nodes_are_tolerated() -> None:
    document = _doc(
        {
            "type": "mystery",
            "children": [_text("kept")],
        }
    )
    assert derive_text(document) == "kept"


def test_malformed_children_are_ignored() -> None:
    assert derive_text({"root": {"type": "root", "children": "nope"}}) == ""
    assert derive_text({"root": {"type": "root", "children": [None, 3, _paragraph()]}}) == ""


@pytest.mark.parametrize(
    "document",
    [
        [],
        "text",
        42,
        {"root": None},
        {"root": []},
        {},
    ],
)
def test_non_object_document_raises_value_error(document: Any) -> None:
    with pytest.raises(ValueError):
        derive_text(document)


def test_derive_text_or_422_returns_text_for_valid_documents() -> None:
    assert derive_text_or_422(_doc(_paragraph(_text("Hello"))), "description_json") == "Hello"
    assert derive_text_or_422(None, "description_json") == ""


@pytest.mark.parametrize(
    "document",
    [
        [],
        "text",
        42,
        {"root": None},
        {"root": []},
        {},
    ],
)
def test_derive_text_or_422_maps_malformed_documents_to_422(document: Any) -> None:
    with pytest.raises(AppError) as excinfo:
        derive_text_or_422(document, "description_json")
    error = excinfo.value
    assert error.code == "invalid_editor_json"
    assert error.status == 422
    assert error.message == "The editor document is invalid."
    assert error.fields == {
        "description_json": ["Send a valid editor document with an object root."]
    }


def test_derive_text_or_422_honours_the_field_argument() -> None:
    with pytest.raises(AppError) as excinfo:
        derive_text_or_422({}, "body_json")
    assert excinfo.value.fields == {
        "body_json": ["Send a valid editor document with an object root."]
    }
