"""Project export tool (single JSON document; tasks/comments capped)."""

from __future__ import annotations

from dispatch_mcp import runtime
from dispatch_mcp.helpers.export import do_export_project
from tests.fakes import FakeClient, make_response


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
