"""External import sources: CSV/JSON/XLSX -> project archive translation."""

from __future__ import annotations

import io
import json
import zipfile
from xml.sax.saxutils import escape

import pytest

from app.editor_text import derive_text
from app.errors import AppError
from app.models import User
from app.services.import_sources import parse_import_source


def caller() -> User:
    return User(id=1, username="importer", display_name="Importer", email="importer@example.com")


def parse(source: str, content: str | bytes, **kwargs):
    data = content.encode("utf-8") if isinstance(content, str) else content
    return parse_import_source(source, data, caller=caller(), **kwargs)


def test_generic_dispatch_csv_round_trips_its_export_columns() -> None:
    body = (
        "key,title,status,priority,assignee,due,created,updated,parent_key\n"
        "DSP-1,Parent task,In Progress,high,importer,2026-02-01,"
        "2026-01-01T00:00:00+00:00,2026-01-02T00:00:00+00:00,\n"
        "DSP-2,Child task,Done,low,,,2026-01-03T00:00:00+00:00,"
        "2026-01-04T00:00:00+00:00,DSP-1\n"
    )
    result = parse("csv", body)
    assert result.errors == []
    payload = result.payload
    assert [task.title for task in payload.tasks] == ["Parent task", "Child task"]
    assert payload.tasks[0].priority == "high"
    assert payload.tasks[0].due_date.isoformat() == "2026-02-01"
    assert payload.tasks[1].parent_task_id == payload.tasks[0].id
    assert [status.name for status in payload.statuses] == ["In Progress", "Done"]
    assert payload.statuses[1].category == "done"
    assert result.mapping["title"] == "title"
    assert result.mapping["parent_key"] == "parent_key"


def test_asana_csv_maps_sections_completion_assignee_and_custom_fields() -> None:
    body = (
        "Task ID,Created At,Completed At,Name,Section/Column,Assignee,"
        "Assignee Email,Due Date,Tags,Notes,Custom Field: Budget\n"
        "1,2026-01-01,,Write docs,Doing,Alice,alice@example.com,2026-02-02,"
        '"infra,docs",Some notes,42\n'
        "2,2026-01-02,2026-01-03,Ship docs,Done,Bob,,, ,,7\n"
    )
    result = parse("asana", body)
    assert result.errors == []
    tasks = result.payload.tasks
    assert [task.title for task in tasks] == ["Write docs", "Ship docs"]
    assert [status.name for status in result.payload.statuses] == ["Doing", "Done"]
    assert tasks[0].assignee_id == 2  # the caller is user 1
    assert [tag.name for tag in tasks[0].tags] == ["infra", "docs"]
    assert tasks[0].custom_fields == {"Budget": "42"}
    assert tasks[1].completed_at is not None


def test_jira_csv_maps_issue_fields_and_custom_fields() -> None:
    body = (
        "Summary,Issue key,Status,Priority,Assignee,Reporter,Created,Updated,"
        "Due date,Description,Labels,Sprint,Parent,Issue Type,Comment,"
        "Custom field (Story Points)\n"
        "Fix login,DSP-10,In Progress,Highest,Alice,Bob,2026-01-01,2026-01-02,"
        "2026-02-01,Login is broken,backend, Sprint 1,DSP-9,Bug,First comment,5\n"
    )
    result = parse("jira", body)
    assert result.errors == []
    task = result.payload.tasks[0]
    assert task.title == "Fix login"
    assert task.key == "DSP-10"
    assert task.priority == "urgent"
    assert task.status.name == "In Progress"
    assert [tag.name for tag in task.tags] == ["backend", "Bug"]
    assert task.custom_fields == {"Story Points": "5"}
    assert result.payload.boards[0].name == "Sprint 1"
    assert result.payload.comments[0].body_text == "First comment"


def test_monday_csv_turns_group_into_a_board_and_unknown_columns_into_fields() -> None:
    body = (
        "Name,Group,Status,Owner,Priority,Date,Budget\n"
        "Design,Backlog,Working on it,Alice,High,2026-02-02,100\n"
    )
    result = parse("monday", body)
    assert result.errors == []
    task = result.payload.tasks[0]
    assert task.status.name == "Working on it"
    assert result.payload.boards[0].name == "Backlog"
    assert task.custom_fields == {"Budget": "100"}


def test_monday_xlsx_is_read_with_the_standard_library() -> None:
    content = _xlsx(
        ["Name", "Group", "Status"],
        [["From Excel", "Sprint", "Done"]],
    )
    result = parse("monday", content)
    assert result.errors == []
    assert result.payload.tasks[0].title == "From Excel"
    assert result.payload.boards[0].name == "Sprint"


def test_trello_json_maps_lists_labels_members_comments_and_checklists() -> None:
    payload = {
        "name": "Board",
        "lists": [
            {"id": "l1", "name": "Doing"},
            {"id": "l2", "name": "Done"},
        ],
        "members": [{"id": "m1", "username": "alice", "fullName": "Alice"}],
        "labels": [{"id": "lb1", "name": "urgent", "color": "red"}],
        "customFields": [{"id": "cf1", "name": "Effort"}],
        "checklists": [{"id": "cl1", "checkItems": [{"name": "step one"}]}],
        "actions": [
            {
                "type": "createCard",
                "date": "2026-01-01T00:00:00Z",
                "data": {"card": {"id": "c1"}},
            },
            {
                "type": "commentCard",
                "date": "2026-01-02T00:00:00Z",
                "memberCreator": {"id": "m1"},
                "data": {"card": {"id": "c1"}, "text": "hello"},
            },
        ],
        "cards": [
            {
                "id": "c1",
                "idShort": 7,
                "name": "Card one",
                "desc": "Body",
                "idList": "l1",
                "idMembers": ["m1"],
                "idLabels": ["lb1"],
                "idChecklists": ["cl1"],
                "customFieldItems": [
                    {"idCustomField": "cf1", "value": {"number": "3"}},
                ],
                "attachments": [{"id": "a1"}],
            },
            {"id": "c2", "name": "Closed card", "idList": "l2", "closed": True},
        ],
    }
    result = parse("trello", json.dumps(payload))
    assert result.errors == []
    tasks = result.payload.tasks
    assert [task.title for task in tasks] == ["Card one", "Closed card"]
    assert tasks[0].status.name == "Doing"
    assert tasks[0].assignee_id == 2
    assert tasks[0].tags[0].name == "urgent"
    assert tasks[0].custom_fields == {"Effort": "3"}
    assert "step one" in tasks[0].description_text
    assert result.payload.comments[0].body_text == "hello"
    assert tasks[1].status.name == "Done"
    assert result.warnings and result.warnings[0].code == "attachments_not_imported"


def test_explicit_column_map_overrides_detection_and_custom_fields() -> None:
    body = "Task,State,My Column\nHello,Doing,x\n"
    result = parse(
        "csv",
        body,
        column_map=json.dumps(
            {"title": "Task", "status": "State", "custom_fields": {"My Column": "my_field"}}
        ),
    )
    assert result.errors == []
    assert result.payload.tasks[0].title == "Hello"
    assert result.payload.tasks[0].custom_fields == {"my_field": "x"}
    assert result.mapping["custom_fields.my_field"] == "My Column"


def test_malformed_rows_are_reported_with_row_numbers() -> None:
    body = (
        "Name,Status,Due date,Priority\n"
        "Good,Doing,2026-01-01,High\n"
        ",Todo,,\n"
        "Bad date,Todo,not-a-date,Weird\n"
    )
    result = parse("csv", body)
    codes = {(message.code, message.row) for message in result.errors}
    assert ("row_missing_title", 3) in codes
    warning_codes = {(message.code, message.row) for message in result.warnings}
    assert ("row_invalid_date", 4) in warning_codes
    assert ("row_unknown_priority", 4) in warning_codes
    assert len(result.payload.tasks) == 2


def test_missing_parent_warns_and_flattens_the_task() -> None:
    body = "Title,Parent key\nChild,DSP-404\n"
    result = parse("csv", body)
    assert result.errors == []
    assert [(message.code, message.row) for message in result.warnings] == [
        ("row_parent_missing", 2)
    ]
    assert result.payload.tasks[0].parent_task_id is None


def test_bad_mapping_and_unsupported_source_are_422_problems() -> None:
    with pytest.raises(AppError) as caught:
        parse("csv", "Title\nA\n", column_map=json.dumps({"title": "Missing"}))
    assert caught.value.code == "import_invalid"
    with pytest.raises(AppError):
        parse("csv", "Title\nA\n", column_map=json.dumps({"nope": "Title"}))
    with pytest.raises(AppError):
        parse("notion", "Title\nA\n")


def test_empty_and_duplicate_header_files_are_rejected() -> None:
    with pytest.raises(AppError):
        parse("csv", "")
    with pytest.raises(AppError):
        parse("csv", "Title,Title\nA,B\n")


def test_binary_xlsx_requires_the_monday_source() -> None:
    with pytest.raises(AppError) as caught:
        parse("csv", b"PK\x03\x04not-really-xlsx")
    assert caught.value.code == "import_invalid"


def test_auto_detects_csv_and_trello_json() -> None:
    assert parse("auto", "Title\nA\n").source == "csv"
    trello = parse("auto", json.dumps({"cards": [], "lists": []}))
    assert trello.source == "trello"


def test_header_only_file_is_an_import_error() -> None:
    result = parse("csv", "Title\n")
    assert [message.code for message in result.errors] == ["empty_source"]


def test_description_documents_derive_plain_text() -> None:
    result = parse("csv", 'Title,Description\nOne,"Line one\nLine two"\n')
    task = result.payload.tasks[0]
    assert derive_text(task.description_json) == "Line one\nLine two"


def _xlsx(headers: list[str], rows: list[list[str]]) -> bytes:
    def column(index: int) -> str:
        name = ""
        index += 1
        while index:
            index, remainder = divmod(index - 1, 26)
            name = chr(ord("A") + remainder) + name
        return name

    def cell(reference: str, value: str) -> str:
        return f'<c r="{reference}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'

    sheet_rows = []
    for row_index, values in enumerate([headers, *rows], start=1):
        cells = "".join(
            cell(f"{column(index)}{row_index}", value) for index, value in enumerate(values)
        )
        sheet_rows.append(f'<row r="{row_index}">{cells}</row>')
    worksheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(sheet_rows)}</sheetData></worksheet>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", worksheet)
    return buffer.getvalue()
