"""External import sources: CSV/JSON/XLSX -> project archive translation."""

from __future__ import annotations

import io
import json
import zipfile
from xml.sax.saxutils import escape

import pytest

import app.services.import_sources as import_sources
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


def test_assignee_username_column_wins_over_the_display_name() -> None:
    body = "Title,Assignee,Assignee username\nTask,Alice Smith,alice\n"
    result = parse("csv", body)
    users = {user.username for user in result.payload.users}
    assert users == {"importer", "alice"}
    assert result.payload.tasks[0].assignee_id == 2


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


def test_done_status_without_a_date_gets_a_completion_stamp() -> None:
    body = "Title,Status\nFinished,Done\nOpen,Todo\n"
    result = parse("csv", body)
    done = result.payload.tasks[0]
    assert done.status.category == "done"
    assert done.completed_at is not None
    assert result.payload.tasks[1].completed_at is None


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


def test_monday_xlsx_reads_shared_strings() -> None:
    content = _xlsx_xml(
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>3</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2" t="s"><v>2</v></c></row>'
        "</sheetData></worksheet>",
        shared=["Name", "Shared task", "Done", "Status"],
    )
    result = parse("monday", content)
    assert result.errors == []
    assert result.payload.tasks[0].title == "Shared task"
    assert result.payload.tasks[0].status.name == "Done"


def test_xlsx_with_entity_declaration_is_rejected() -> None:
    bomb = (
        '<!DOCTYPE worksheet [<!ENTITY a "aaaaaaaaaa">]>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="inlineStr"><is><t>&a;</t></is></c></row>'
        "</sheetData></worksheet>"
    )
    with pytest.raises(AppError) as caught:
        parse("monday", _xlsx_xml(bomb))
    assert caught.value.code == "import_invalid"
    assert "DTD or entity" in caught.value.message


def test_utf16_xlsx_xml_cannot_hide_a_dtd() -> None:
    # Byte-oriented declaration scanning is blind to UTF-16; the reader
    # rejects the encoding instead of letting a hidden DTD expand entities.
    bomb = (
        '<!DOCTYPE worksheet [<!ENTITY a "aaaaaaaaaa">]>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>&a;</t></is></c>'
        "</row></sheetData></worksheet>"
    )
    with pytest.raises(AppError) as caught:
        parse("monday", _xlsx_xml(bomb.encode("utf-16")))
    assert caught.value.code == "import_invalid"
    assert "UTF-8" in caught.value.message


def test_bomless_declarationless_utf16_xlsx_cannot_hide_a_dtd() -> None:
    # UTF-16LE without a BOM or an XML declaration: the DTD is hidden between
    # NUL bytes, so the byte scan and expat auto-detection must both be closed.
    bomb = (
        '<!DOCTYPE worksheet [<!ENTITY a "aaaaaaaaaa">]>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>&a;</t></is></c>'
        "</row></sheetData></worksheet>"
    )
    with pytest.raises(AppError) as caught:
        parse("monday", _xlsx_xml(bomb.encode("utf-16-le")))
    assert caught.value.code == "import_invalid"
    assert "UTF-8" in caught.value.message


def test_benign_bomless_utf16_xlsx_is_rejected_cleanly() -> None:
    worksheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Name</t></is></c>'
        "</row></sheetData></worksheet>"
    )
    with pytest.raises(AppError) as caught:
        parse("monday", _xlsx_xml(worksheet.encode("utf-16-le")))
    assert caught.value.code == "import_invalid"
    assert "UTF-8" in caught.value.message


def test_malformed_xlsx_xml_is_a_problem_not_a_500() -> None:
    with pytest.raises(AppError) as caught:
        parse("monday", _xlsx_xml("<worksheet><row"))
    assert caught.value.code == "import_invalid"
    assert "not valid XML" in caught.value.message


def test_malformed_xlsx_zip_is_a_problem_not_a_500() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", "<worksheet/>")
    data = bytearray(buffer.getvalue())
    # Corrupt the compressed payload while keeping the central directory.
    data[30] ^= 0xFF
    with pytest.raises(AppError) as caught:
        parse("monday", bytes(data))
    assert caught.value.code == "import_invalid"


def test_xlsx_compression_ratio_is_bounded() -> None:
    inflated = "<worksheet>" + (" " * (2 * 1024 * 1024)) + "<sheetData/></worksheet>"
    with pytest.raises(AppError) as caught:
        parse("monday", _xlsx_xml(inflated))
    assert caught.value.code == "import_invalid"
    assert "compression ratio" in caught.value.message


def test_xlsx_entry_count_is_bounded() -> None:
    extras = {f"xl/media/file{index}.bin": b"x" for index in range(import_sources.MAX_XLSX_ENTRIES)}
    with pytest.raises(AppError) as caught:
        parse("monday", _xlsx_xml("<worksheet><sheetData/></worksheet>", extra_entries=extras))
    assert caught.value.code == "import_invalid"
    assert "zip entries" in caught.value.message


def test_xlsx_uncompressed_entry_size_is_bounded(monkeypatch) -> None:
    monkeypatch.setattr(import_sources, "MAX_XLSX_ENTRY_BYTES", 10)
    with pytest.raises(AppError) as caught:
        parse("monday", _xlsx_xml("<worksheet><sheetData/></worksheet>"))
    assert caught.value.code == "import_invalid"
    assert "supported size" in caught.value.message


def test_xlsx_row_cap_stops_parsing(monkeypatch) -> None:
    monkeypatch.setattr(import_sources, "MAX_SOURCE_ROWS", 2)
    content = _xlsx(["Name"], [["one"], ["two"], ["three"]])
    result = parse("monday", content)
    assert len(result.payload.tasks) == 2
    assert "too_many_rows" in {message.code for message in result.errors}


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


def test_trello_type_confused_action_data_is_ignored() -> None:
    payload = {
        "cards": [{"id": "c1", "name": "One", "idList": "l1"}],
        "actions": [{"type": "commentCard", "data": [1, 2]}],
    }
    result = parse("trello", json.dumps(payload))
    assert result.errors == []
    assert len(result.payload.tasks) == 1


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


def test_duplicate_source_key_is_a_warning_after_renaming() -> None:
    body = "Title,Task key\nOne,DUP-1\nTwo,DUP-1\n"
    result = parse("csv", body)
    assert result.errors == []
    assert [(message.code, message.row) for message in result.warnings] == [
        ("row_duplicate_key", 3)
    ]
    assert [task.key for task in result.payload.tasks] == ["DUP-1", "DUP-1#3"]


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


def test_xlsx_duplicate_headers_are_rejected() -> None:
    worksheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1">'
        '<c r="A1" t="inlineStr"><is><t>Name</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>name</t></is></c>'
        "</row></sheetData></worksheet>"
    )
    with pytest.raises(AppError):
        parse("monday", _xlsx_xml(worksheet))


def test_deeply_nested_json_inputs_are_problems_not_recursion_errors() -> None:
    with pytest.raises(AppError):
        parse("csv", "Title\nA\n", column_map="[" * 20000 + "]" * 20000)
    with pytest.raises(AppError):
        parse("trello", "[" * 20000 + "]" * 20000)


def test_utf16_csv_export_is_decoded() -> None:
    body = "Title,Status\r\nUnicode,Doing\r\n".encode("utf-16")
    result = parse("csv", body)
    assert result.payload.tasks[0].title == "Unicode"
    assert result.payload.tasks[0].status.name == "Doing"


def test_malformed_utf16_csv_is_a_problem_not_a_500() -> None:
    with pytest.raises(AppError) as caught:
        parse("csv", b"\xff\xfeA")
    assert caught.value.code == "import_invalid"
    assert "UTF-16" in caught.value.message


def test_trello_row_cap_stops_parsing(monkeypatch) -> None:
    monkeypatch.setattr(import_sources, "MAX_SOURCE_ROWS", 1)
    payload = {
        "cards": [
            {"id": "c1", "name": "One", "idList": "l1"},
            {"id": "c2", "name": "Two", "idList": "l1"},
        ]
    }
    result = parse("trello", json.dumps(payload))
    assert len(result.payload.tasks) == 1
    assert "too_many_rows" in {message.code for message in result.errors}


def test_import_source_registry_metadata_and_capabilities() -> None:
    specs = import_sources.list_import_source_specs()
    assert [spec.id for spec in specs] == ["dispatch", "csv", "asana", "monday", "trello", "jira"]
    assert import_sources.IMPORT_SOURCE_REGISTRY == {spec.id: spec for spec in specs}
    for spec in specs:
        assert spec.label and spec.short and spec.hint and spec.accept
        assert spec.extensions
        assert spec.kind in {"archive", "tabular", "json"}
        assert (spec.parse is None) == spec.capabilities.is_native_archive
    assert {spec.id for spec in specs if spec.detect is not None} == {
        "dispatch",
        "csv",
        "monday",
        "trello",
    }
    dispatch = import_sources.get_import_source_spec("dispatch")
    assert dispatch is not None
    assert dispatch.capabilities.is_native_archive is True
    assert dispatch.parse is None
    assert {spec.id for spec in specs if spec.capabilities.supports_column_map} == {
        "csv",
        "asana",
        "monday",
        "jira",
    }
    assert import_sources.get_import_source_spec("notion") is None


def test_unknown_source_fails_closed_with_registry_ids() -> None:
    with pytest.raises(AppError) as caught:
        parse("notion", "Title\nA\n")
    assert caught.value.code == "import_invalid"
    detail = caught.value.fields["file"][0]
    for source_id in ("dispatch", "csv", "asana", "monday", "trello", "jira"):
        assert source_id in detail


def test_auto_detection_uses_registry_detectors() -> None:
    assert import_sources.detect_import_source("board.xlsx", b"PK\x03\x04") == "monday"
    assert (
        import_sources.detect_import_source("export.json", b'{"format_version": "1.0.0"}')
        == "dispatch"
    )
    assert import_sources.detect_import_source("export.csv", b"Title\nA\n") == "csv"


def test_generated_frontend_import_source_metadata_is_current() -> None:
    from tools import generate_ui_metadata

    committed = generate_ui_metadata.IMPORT_SOURCE_TARGET.read_text(encoding="utf-8")
    assert committed == generate_ui_metadata.render_import_source_metadata()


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
    return _xlsx_xml(worksheet)


def _xlsx_xml(
    worksheet: str | bytes,
    *,
    shared: list[str] | None = None,
    extra_entries: dict[str, bytes] | None = None,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", worksheet)
        if shared is not None:
            items = "".join(f"<si><t>{escape(item)}</t></si>" for item in shared)
            archive.writestr(
                "xl/sharedStrings.xml",
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"{items}</sst>",
            )
        for name, data in (extra_entries or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()
