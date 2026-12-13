"""Task read tools (offset list, get/by-key, cursor activity, tags, attachments)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.tasks import (
    do_get_task,
    do_get_task_by_key,
    do_list_project_activity,
    do_list_tags,
    do_list_task_activity,
    do_list_task_attachments,
    do_list_tasks,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

TASKS = [
    {"id": 1, "key": "DSP-1", "title": "First"},
    {"id": 2, "key": "DSP-2", "title": "Second"},
    {"id": 3, "key": "DSP-3", "title": "Third"},
]


class TestListTasks:
    def test_maps_page_to_offset_and_probes_one_extra_row(self):
        client = FakeClient([make_response({"items": TASKS})])
        result = do_list_tasks(client, 11, page=2, limit=2)
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/tasks")
        # The API takes limit/offset, never a page param.
        assert call.params == {"offset": 2, "limit": 3}
        # The probe row is trimmed from the returned page.
        assert result["items"] == TASKS[:2]
        assert result["total_count"] is None
        assert result["has_more"] is True
        assert result["next_page"] == 3

    def test_filters_pass_through(self):
        client = FakeClient([make_response({"items": TASKS[:1]})])
        result = do_list_tasks(
            client,
            11,
            page=1,
            limit=10,
            status_id=[4, 5],
            status_category="todo",
            assignee_me=True,
            due="overdue",
            tag_id=[9],
            q="fix",
        )
        assert result["items"] == TASKS[:1]
        assert client.calls[0].params == {
            "status_id": [4, 5],
            "status_category": "todo",
            "assignee_id": "me",
            "due": "overdue",
            "tag_id": [9],
            "q": "fix",
            "offset": 0,
            "limit": 11,
        }

    def test_assignee_and_parent_ids_are_stringified(self):
        client = FakeClient([make_response({"items": []})])
        do_list_tasks(client, 11, assignee_id=7, parent_task_id=8)
        params = client.calls[0].params
        assert params is not None
        assert params["assignee_id"] == "7"
        assert params["parent_task_id"] == "8"

    def test_top_level_only_maps_to_parent_none(self):
        client = FakeClient([make_response({"items": []})])
        do_list_tasks(client, 11, top_level_only=True)
        params = client.calls[0].params
        assert params is not None
        assert params["parent_task_id"] == "none"

    def test_conflicting_assignee_filters_fail_before_any_request(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_list_tasks(client, 11, assignee_id=7, assignee_me=True)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []


class TestGetTask:
    def test_by_id_path(self):
        payload = {"id": 5, "key": "DSP-5", "subtasks": [], "tags": []}
        client = FakeClient([make_response(payload)])
        assert do_get_task(client, 5) == payload
        assert (client.calls[0].method, client.calls[0].path) == ("GET", "/tasks/5")

    def test_by_key_path(self):
        payload = {"id": 5, "key": "DSP-5", "title": "T", "status_id": 1}
        client = FakeClient([make_response(payload)])
        assert do_get_task_by_key(client, 11, "DSP-5") == payload
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/tasks/key/DSP-5")


class TestListTaskActivity:
    def test_first_page_sends_after_id_cursor_and_limit_probe(self):
        rows = [{"id": 1, "verb": "task.created"}]
        client = FakeClient([make_response({"items": rows})])
        result = do_list_task_activity(client, 5)
        assert result["items"] == rows
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/tasks/5/activity")
        assert call.params == {"after_id": 0, "limit": 51}

    def test_second_page_walks_cursor_to_last_returned_id(self):
        page1 = [{"id": 10}, {"id": 11}, {"id": 12}]
        page2 = [{"id": 13}, {"id": 14}]
        client = FakeClient([make_response({"items": page1}), make_response({"items": page2})])
        result = do_list_task_activity(client, 5, page=2, limit=2)
        assert result["items"] == page2
        assert result["has_more"] is False
        assert client.calls[0].params == {"after_id": 0, "limit": 3}
        # Cursor advances past the last item returned on page 1 (id 11).
        assert client.calls[1].params == {"after_id": 11, "limit": 3}

    def test_page_beyond_exhausted_cursor_returns_empty(self):
        client = FakeClient([make_response({"items": [{"id": 1}]})])
        result = do_list_task_activity(client, 5, page=3, limit=2)
        assert result["items"] == []
        assert result["has_more"] is False
        assert result["next_page"] is None
        assert len(client.calls) == 1


class TestListProjectActivity:
    def test_path_and_cursor_seed(self):
        rows = [{"id": 42, "verb": "comment.added"}]
        client = FakeClient([make_response({"items": rows})])
        result = do_list_project_activity(client, 11, after_id=40)
        assert result["items"] == rows
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/activity")
        assert call.params == {"after_id": 40, "limit": 51}


class TestListTags:
    def test_unpaginated_sliced_locally(self):
        tags = [{"id": 1, "name": "bug"}, {"id": 2, "name": "feat"}]
        client = FakeClient([make_response({"items": tags})])
        result = do_list_tags(client, 7, page=2, limit=1)
        assert result["items"] == tags[1:]
        assert result["total_count"] == 2
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/tags")
        assert call.params is None


class TestListTaskAttachments:
    def test_metadata_only_unpaginated(self):
        rows = [{"id": 3, "filename": "a.txt", "size_bytes": 12}]
        client = FakeClient([make_response({"items": rows})])
        result = do_list_task_attachments(client, 5)
        assert result["items"] == rows
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/tasks/5/attachments")
        assert call.params is None
