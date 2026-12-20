"""Project export/import tools (single JSON document; export capped)."""

from __future__ import annotations

import json

import pytest

from dispatch_mcp import runtime
from dispatch_mcp.helpers.export import (
    do_export_project,
    do_export_workspace,
    do_import_project,
    do_import_tasks,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

_DOCUMENT = {
    "format_version": "1.0.0",
    "source_project_key": "DSP",
    "project": {"id": 11, "name": "Dispatch"},
    "tasks": [{"id": 1, "key": "DSP-1"}],
}

_REPORT = {
    "dry_run": False,
    "valid": True,
    "project": {"id": 42, "name": "Dispatch (imported)"},
    "counts": {
        "statuses": 3,
        "boards": 1,
        "tasks": 1,
        "subtasks": 0,
        "tags_created": 0,
        "tags_reused": 0,
        "comments": 0,
        "attachments": 0,
        "relations": 0,
        "watchers": 0,
    },
    "warnings": [{"code": "user_unmapped", "message": "dropped watcher 3"}],
    "errors": [],
    "id_map": {
        "statuses": {"1": 10},
        "boards": {"2": 20},
        "tasks": {"1": 30},
        "comments": {},
        "attachments": {},
        "tags": {},
        "users": {},
        "task_keys": {"DSP-1": "IMP-1"},
    },
}


def _payload(tasks: int, comments: int) -> dict[str, object]:
    return {
        "project": {"id": 11, "name": "Dispatch"},
        "statuses": [{"id": 1, "name": "Todo"}, {"id": 2, "name": "Done"}],
        "boards": [{"id": 1, "name": "Main"}],
        "tasks": [{"id": i} for i in range(1, tasks + 1)],
        "comments": [{"id": i} for i in range(1, comments + 1)],
    }


class TestExportProject:
    def test_small_export_returned_whole_without_truncated_flag(self):
        client = FakeClient([make_response(_payload(2, 1))])
        result = do_export_project(client, 11)
        assert result == _payload(2, 1)
        assert "truncated" not in result
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/export")
        assert call.params == {"format": "json"}

    def test_tasks_and_comments_capped_at_max_rows_with_truncated_flag(self):
        runtime.set_max_rows(2)
        client = FakeClient([make_response(_payload(3, 4))])
        result = do_export_project(client, 11)
        assert result["tasks"] == [{"id": 1}, {"id": 2}]
        assert result["comments"] == [{"id": 1}, {"id": 2}]
        assert result["truncated"] is True
        # Catalog lists are left intact.
        assert result["statuses"] == _payload(0, 0)["statuses"]
        assert result["boards"] == _payload(0, 0)["boards"]
        assert result["project"] == {"id": 11, "name": "Dispatch"}


class TestExportWorkspace:
    def test_composes_project_exports_within_the_row_budget(self):
        runtime.set_max_rows(3)
        client = FakeClient(
            [
                make_response({"id": 5, "role": "admin"}),
                make_response({"items": [{"id": 11}, {"id": 12}]}),
                make_response({**_payload(2, 0), "project": {"id": 11}}),
                make_response({**_payload(2, 2), "project": {"id": 12}}),
            ]
        )
        result = do_export_workspace(client, 5)
        assert result["workspace_id"] == 5
        assert [project["project"]["id"] for project in result["projects"]] == [11, 12]
        # The budget is shared across projects: 2 tasks from the first leave
        # one row for the second, whose tasks/comments are then truncated.
        assert result["projects"][1]["tasks"] == [{"id": 1}]
        assert result["projects"][1]["comments"] == []
        assert result["projects"][1]["truncated"] is True
        assert result["truncated"] is True
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/workspaces/5"),
            ("GET", "/workspaces/5/projects"),
            ("GET", "/projects/11/export"),
            ("GET", "/projects/12/export"),
        ]

    def test_project_listing_overflow_sets_truncated(self):
        runtime.set_max_rows(1)
        client = FakeClient(
            [
                make_response({"id": 5, "role": "owner"}),
                make_response({"items": [{"id": 11}, {"id": 12}]}),
                make_response(_payload(0, 0)),
            ]
        )
        result = do_export_workspace(client, 5)
        assert result["truncated"] is True
        assert len(result["projects"]) == 1

    def test_non_admin_workspace_is_forbidden_before_listing(self):
        client = FakeClient([make_response({"id": 5, "role": "member"})])
        with pytest.raises(DispatchMcpError) as caught:
            do_export_workspace(client, 5)
        assert caught.value.code == "FORBIDDEN"
        assert [(call.method, call.path) for call in client.calls] == [("GET", "/workspaces/5")]

    def test_viewer_project_is_skipped_and_reported(self):
        forbidden = make_response(
            {
                "type": "about:blank",
                "title": "Forbidden",
                "status": 403,
                "detail": "insufficient role",
                "code": "forbidden",
            },
            status=403,
        )
        client = FakeClient(
            [
                make_response({"id": 5, "role": "admin"}),
                make_response({"items": [{"id": 11}, {"id": 12}]}),
                forbidden,
                make_response({**_payload(1, 0), "project": {"id": 12}}),
            ]
        )
        result = do_export_workspace(client, 5)
        assert [project["project"]["id"] for project in result["projects"]] == [12]
        assert [(item["project_id"], item["code"]) for item in result["skipped"]] == [
            (11, "FORBIDDEN")
        ]
        assert "insufficient role" in result["skipped"][0]["message"]


class TestImportProject:
    def test_multipart_request_and_report_passthrough(self):
        client = FakeClient([make_response(_REPORT)])
        result = do_import_project(client, 7, _DOCUMENT, dry_run=False)
        assert result == _REPORT
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/import")
        assert call.params is None
        body = call.content
        assert body is not None
        assert b'name="workspace_id"\r\n\r\n7\r\n' in body
        assert b'name="dry_run"\r\n\r\nfalse\r\n' in body
        encoded = json.dumps(_DOCUMENT, ensure_ascii=False, separators=(",", ":")).encode()
        assert (
            b'name="file"; filename="export.json"\r\n'
            b"Content-Type: application/json\r\n\r\n" + encoded + b"\r\n"
        ) in body
        assert b"user_map" not in body

    def test_dry_run_defaults_to_true(self):
        client = FakeClient([make_response({**_REPORT, "dry_run": True, "project": None})])
        do_import_project(client, 7, _DOCUMENT)
        assert b'name="dry_run"\r\n\r\ntrue\r\n' in (client.calls[0].content or b"")

    def test_user_map_is_sent_as_a_json_string_field(self):
        client = FakeClient([make_response(_REPORT)])
        do_import_project(client, 7, _DOCUMENT, user_map={"alice": "bob", "2": "carol@example.com"})
        body = client.calls[0].content or b""
        expected = json.dumps(
            {"alice": "bob", "2": "carol@example.com"}, sort_keys=True, separators=(",", ":")
        ).encode()
        assert b'name="user_map"\r\n\r\n' + expected + b"\r\n" in body

    def test_read_only_mode_blocks_before_the_request(self):
        runtime.set_read_only(True)
        client = FakeClient([make_response(_REPORT)])
        with pytest.raises(DispatchMcpError) as caught:
            do_import_project(client, 7, _DOCUMENT)
        assert caught.value.code == "READ_ONLY"
        assert client.calls == []

    def test_non_json_document_fails_before_the_request(self):
        client = FakeClient([make_response(_REPORT)])
        with pytest.raises(DispatchMcpError) as caught:
            do_import_project(client, 7, {"bad": float("nan")})
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_truncated_document_is_rejected_before_the_request(self):
        client = FakeClient([make_response(_REPORT)])
        with pytest.raises(DispatchMcpError) as caught:
            do_import_project(client, 7, {**_DOCUMENT, "truncated": True})
        assert caught.value.code == "INVALID_INPUT"
        assert "truncated" in caught.value.message
        assert "DISPATCH_MAX_ROWS" in caught.value.message
        assert client.calls == []

    def test_truncated_export_cannot_be_imported(self):
        runtime.set_max_rows(1)
        exported = do_export_project(FakeClient([make_response(_payload(2, 0))]), 11)
        assert exported["truncated"] is True
        client = FakeClient([make_response(_REPORT)])
        with pytest.raises(DispatchMcpError):
            do_import_project(client, 7, exported)
        assert client.calls == []

    def test_explicit_untruncated_flag_is_accepted(self):
        client = FakeClient([make_response(_REPORT)])
        do_import_project(client, 7, {**_DOCUMENT, "truncated": False})
        assert len(client.calls) == 1

    def test_utf8_document_is_encoded_without_ascii_escapes(self):
        document = {"project": {"name": "Café ☕"}, "tasks": []}
        client = FakeClient([make_response(_REPORT)])
        do_import_project(client, 7, document)
        body = client.calls[0].content or b""
        expected = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        assert expected in body
        assert b"Caf\\u00e9" not in body


class TestImportTasks:
    def test_sends_source_mapping_and_text_file(self):
        client = FakeClient([make_response(_REPORT)])
        do_import_tasks(
            client,
            7,
            "Title,State\nHello,Doing\n",
            source="csv",
            column_map={"title": "Title", "status": "State"},
            project_name="Imported CSV",
            dry_run=False,
            user_map={"alice": "bob"},
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/import")
        body = call.content or b""
        assert b'name="workspace_id"\r\n\r\n7\r\n' in body
        assert b'name="dry_run"\r\n\r\nfalse\r\n' in body
        assert b'name="source"\r\n\r\ncsv\r\n' in body
        assert b'name="project_name"\r\n\r\nImported CSV\r\n' in body
        assert b'name="column_map"\r\n\r\n{"status":"State","title":"Title"}\r\n' in body
        assert b'name="user_map"\r\n\r\n{"alice":"bob"}\r\n' in body
        assert (
            b'name="file"; filename="import.csv"\r\nContent-Type: text/csv\r\n\r\n'
            b"Title,State\nHello,Doing\n\r\n" in body
        )

    def test_trello_json_uses_a_json_file_part(self):
        client = FakeClient([make_response(_REPORT)])
        do_import_tasks(client, 7, '{"cards": []}', source="trello")
        body = client.calls[0].content or b""
        assert b'filename="import.json"' in body
        assert b"Content-Type: application/json" in body
        assert b'name="dry_run"\r\n\r\ntrue\r\n' in body
        assert b'name="project_name"\r\n\r\nTrello import\r\n' in body

    def test_auto_source_omits_project_name(self):
        client = FakeClient([make_response(_REPORT)])
        do_import_tasks(client, 7, '{"format_version": "1.0.0"}', source="auto")
        body = client.calls[0].content or b""
        assert b"project_name" not in body
        assert b'name="source"\r\n\r\nauto\r\n' in body

    def test_auto_source_rejects_an_explicit_project_name(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_import_tasks(client, 7, "Title\nA\n", source="auto", project_name="Named")
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_empty_text_fails_before_the_request(self):
        client = FakeClient([make_response(_REPORT)])
        with pytest.raises(DispatchMcpError) as caught:
            do_import_tasks(client, 7, "   ")
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []
