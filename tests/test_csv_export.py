"""Shared CSV export helpers: formula safety, rendering and BOM responses."""

from __future__ import annotations

from app.csv_export import (
    CSV_BOM,
    CSV_MEDIA_TYPE,
    csv_cell,
    csv_response,
    csv_row,
    render_csv_rows,
)


def test_csv_cell_neutralises_formula_triggers_after_whitespace() -> None:
    assert csv_cell("=1+1") == "'=1+1"
    assert csv_cell("  +cmd") == "'  +cmd"
    assert csv_cell("\t@SUM(A1:A9)") == "'\t@SUM(A1:A9)"
    assert csv_cell("-2") == "'-2"
    assert csv_cell("|cmd") == "'|cmd"
    assert csv_cell("%SUM") == "'%SUM"
    assert csv_cell("plain") == "plain"
    assert csv_cell(None) == ""


def test_csv_row_and_render_csv_rows_quote_and_terminate() -> None:
    body = render_csv_rows(
        [
            ("name", "note"),
            ("a,b", 'say "hi"\nnext'),
            (None, "=formula"),
        ]
    )
    assert body == 'name,note\n"a,b","say ""hi""\nnext"\n,\'=formula\n'


def test_render_csv_rows_honours_crlf() -> None:
    assert render_csv_rows([("a", "b"), ("c", "d")], lineterminator="\r\n") == "a,b\r\nc,d\r\n"


class _RecordingResponse:
    def __init__(self, content: str, *, media_type: str, headers: dict[str, str]) -> None:
        self.content = content
        self.media_type = media_type
        self.headers = headers


def test_csv_response_adds_one_bom_and_attachment_headers() -> None:
    response = csv_response("a,b\n", "export.csv", _RecordingResponse)
    assert response.content == CSV_BOM + "a,b\n"
    assert response.media_type == CSV_MEDIA_TYPE
    assert response.headers == {"Content-Disposition": 'attachment; filename="export.csv"'}

    already_bom = csv_response(CSV_BOM + "a,b\n", "export.csv", _RecordingResponse)
    assert already_bom.content == CSV_BOM + "a,b\n"


def test_csv_row_stringifies_non_string_values() -> None:
    assert csv_row((1, None, True)) == ["1", "", "True"]
