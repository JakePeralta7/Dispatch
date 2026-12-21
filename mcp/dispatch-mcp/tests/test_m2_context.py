"""M2 / EAB-107: context surface, tool selection, limits, details and errors."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from mcp.types import CallToolRequestParams

from dispatch_mcp import helpers, outputs, runtime, server, toolsets
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers.search import do_search
from dispatch_mcp.helpers.tasks import do_list_tasks
from dispatch_mcp.runtime import DispatchMcpError, error_details
from tests.fakes import FakeClient, call_tool, make_response

EXPORT_TOOLS = {
    "export_project",
    "export_workspace",
    "export_dashboard_csv",
    "export_timesheet_csv",
    "export_project_time_csv",
}
META_TOOLS = {"search_tools", "get_tool_details"}


def _all_tools() -> dict[str, object]:
    helpers.register_writes()
    return {tool.name: tool for tool in asyncio.run(runtime.mcp.list_tools())}


def _run_handler(name: str, arguments: dict[str, object]):
    return asyncio.run(
        runtime.mcp._handle_call_tool(
            None,
            CallToolRequestParams(name=name, arguments=arguments),
        )
    )


def _real_client(responses: list[object]) -> tuple[DispatchClient, object]:
    from dispatch_client.testing import FakeTransport

    transport = FakeTransport(responses)
    client = DispatchClient(
        "https://dispatch.invalid",
        api_token="secret-token",
        transport=transport,
    )
    return client, transport


class TestLimitsAndPaginationHints:
    def test_default_list_limit_is_20(self):
        client = FakeClient([make_response({"items": []})])
        do_list_tasks(client, 11)
        assert client.calls[0].params == {"offset": 0, "limit": 21}

    def test_has_more_envelope_includes_hint_and_last_page_omits_it(self):
        client = FakeClient(
            [
                make_response({"items": [{"id": 1}, {"id": 2}, {"id": 3}]}),
                make_response({"items": [{"id": 1}]}),
            ]
        )
        first = do_list_tasks(client, 11, limit=2)
        assert first["items"] == [{"id": 1}, {"id": 2}]
        assert first["has_more"] is True
        assert first["next_page"] == 2
        assert "page=2 and limit=2" in first["hint"]
        assert "defaults to 20" in first["hint"]
        assert "concise" in first["hint"]

        second = do_list_tasks(client, 11, limit=2)
        assert second["has_more"] is False
        assert "hint" not in second

    def test_hint_reports_configured_cap(self):
        runtime.set_max_rows(3)
        client = FakeClient([make_response({"items": [{"id": i} for i in range(4)]})])
        result = do_list_tasks(client, 11, limit=10)
        assert client.calls[0].params == {"offset": 0, "limit": 4}
        assert result["returned_count"] == 3
        assert result["has_more"] is True
        assert "capped at 3" in result["hint"]
        assert "limit=3" in result["hint"]

    def test_search_at_api_row_cap_still_adds_hint(self):
        rows = [{"task_id": i, "key": f"DSP-{i}", "matched_in": "title"} for i in range(50)]
        client = FakeClient([make_response({"items": rows, "next_cursor": "cursor-1"})])
        result = do_search(client, "test", limit=50)
        assert result["returned_count"] == 50
        assert result["has_more"] is True
        assert result["next_page"] == 2
        assert "page=2 and limit=50" in result["hint"]
        assert "concise" in result["hint"]


class TestConciseDetail:
    ROW = {
        "id": 5,
        "key": "DSP-5",
        "title": "Fix login",
        "status_id": 2,
        "description_text": "long prose",
        "description_json": {"type": "doc", "content": []},
        "custom_fields": {"legacy": True},
        "custom_field_values": [{"field_id": 1, "value": "x"}],
        "assignee": None,
        "subtasks": [{"id": 6}],
        "updated_at": "2026-01-01T00:00:00Z",
    }

    def test_read_tools_expose_detail_except_exports_and_meta(self):
        tools = _all_tools()
        detailed = []
        for name, tool in tools.items():
            props = tool.input_schema.get("properties", {})
            read_only = bool(tool.annotations and tool.annotations.read_only_hint)
            if read_only and name not in EXPORT_TOOLS and name not in META_TOOLS:
                assert "detail" in props, name
                detailed.append(name)
            else:
                assert "detail" not in props, name
        assert len(detailed) == 77
        schema = tools["list_tasks"].input_schema
        assert schema["properties"]["detail"]["enum"] == ["concise", "detailed"]
        assert "default" not in schema["properties"]["detail"] or (
            schema["properties"]["detail"]["default"] == "detailed"
        )

    def test_concise_list_compacts_items_only_while_keeping_envelope(self):
        tool_map = _all_tools()
        assert "list_tasks" in tool_map
        runtime.set_client(
            FakeClient(
                [
                    make_response({"items": [dict(self.ROW)]}),
                    make_response({"items": [dict(self.ROW)]}),
                ]
            )
        )
        concise = call_tool("list_tasks", {"project_id": 11, "detail": "concise"})
        detailed = call_tool("list_tasks", {"project_id": 11, "detail": "detailed"})
        compact = concise.structured_content
        full = detailed.structured_content
        assert set(compact) == set(full)  # envelope keys preserved
        assert compact["returned_count"] == full["returned_count"] == 1
        item = compact["items"][0]
        assert item["id"] == 5 and item["key"] == "DSP-5" and item["status_id"] == 2
        assert "Fix login" in item["title"]
        for dropped in (
            "description_text",
            "description_json",
            "custom_fields",
            "custom_field_values",
            "assignee",
            "subtasks",
        ):
            assert dropped not in item
            assert dropped in full["items"][0]
        assert "long prose" in full["items"][0]["description_text"]

    def test_concise_get_object_drops_heavy_top_level_fields(self):
        runtime.set_client(
            FakeClient(
                [make_response({"id": 5, "title": "T", "description_text": "x", "tags": []})]
            )
        )
        result = call_tool("get_task", {"task_id": 5, "detail": "concise"})
        content = result.structured_content
        assert content["id"] == 5
        assert "description_text" not in content
        assert "tags" not in content

    def test_concise_approval_drops_nested_votes_and_history(self):
        _all_tools()
        approval = {
            "task_id": 5,
            "state": "pending",
            "policy": "all",
            "round": 1,
            "version": 2,
            "approvers": [{"decision": "pending", "user": {"id": 7, "username": "ada"}}],
            "history": [{"id": 1, "action": "requested", "state": "pending"}],
            "can_decide": True,
        }
        runtime.set_client(
            FakeClient(
                [
                    make_response(approval),
                    make_response(approval),
                    make_response({"items": [{"task_id": i} for i in range(25)]}),
                ]
            )
        )
        concise = call_tool(
            "get_task_approval", {"task_id": 5, "detail": "concise"}
        ).structured_content
        detailed = call_tool(
            "get_task_approval", {"task_id": 5, "detail": "detailed"}
        ).structured_content
        assert concise["task_id"] == 5 and concise["state"] == "pending"
        assert concise["version"] == 2 and concise["can_decide"] is True
        for dropped in ("approvers", "history"):
            assert dropped not in concise and dropped in detailed
        listed = call_tool("list_approvals", {}).structured_content
        assert listed["returned_count"] == 20
        assert listed["has_more"] is True
        assert "page=2 and limit=20" in listed["hint"]

    def test_concise_dashboard_keeps_widgets_and_filters(self):
        _all_tools()
        data = {
            "dashboard_id": 5,
            "name": "Ops",
            "workspace_id": 7,
            "generated_at": "2026-01-01T00:00:00Z",
            "project_ids": [11],
            "filters": {"timezone": "UTC"},
            "widgets": [
                {
                    "widget_id": 1,
                    "kind": "count",
                    "title": "By status",
                    "total": 2,
                    "buckets": [{"key": "todo", "label": "Todo", "count": 2}],
                    "completion": [],
                    "overdue": None,
                    "workload": [],
                }
            ],
        }
        config = {
            "id": 5,
            "name": "Ops",
            "sharing": "private",
            "filters": {"timezone": "UTC"},
            "widgets": [{"id": 1, "kind": "count", "title": "By status"}],
        }
        runtime.set_client(
            FakeClient(
                [
                    make_response(data),
                    make_response(data),
                    make_response(data),
                    make_response(config),
                ]
            )
        )
        concise = call_tool(
            "get_dashboard_data", {"dashboard_id": 5, "detail": "concise"}
        ).structured_content
        detailed = call_tool(
            "get_dashboard_data", {"dashboard_id": 5, "detail": "detailed"}
        ).structured_content
        assert concise["widgets"] == detailed["widgets"]
        assert concise["widgets"][0]["widget_id"] == 1
        assert concise["widgets"][0]["total"] == 2
        assert "By status" in concise["widgets"][0]["title"]
        assert "UTC" in concise["filters"]["timezone"]
        project = call_tool(
            "get_project_dashboard", {"project_id": 11, "detail": "concise"}
        ).structured_content
        assert project["widgets"] == concise["widgets"]
        dashboard = call_tool(
            "get_dashboard", {"dashboard_id": 5, "detail": "concise"}
        ).structured_content
        assert len(dashboard["widgets"]) == 1
        assert "By status" in dashboard["widgets"][0]["title"]
        assert "UTC" in dashboard["filters"]["timezone"]


class TestTypedOutputSchemas:
    def test_every_tool_has_a_typed_output_schema(self):
        tools = _all_tools()
        assert len(tools) == 229
        for name, tool in tools.items():
            schema = tool.output_schema
            assert schema, name
            assert "DictOutput" not in str(schema.get("title", "")), name
            assert "properties" in schema or "anyOf" in schema, name
        assert "properties" in tools["delete_task"].output_schema
        assert "PlanResult" in tools["delete_task"].output_schema.get("$defs", {})
        assert "properties" in tools["search_tools"].output_schema
        assert "anyOf" in tools["bulk_delete_tasks"].output_schema
        assert "anyOf" in tools["rotate_webhook_secret"].output_schema
        assert tools["export_workspace"].output_schema["properties"]["projects"]["type"] == "array"

    def test_list_output_schemas_type_their_items_and_hint(self):
        tools = _all_tools()
        list_schema = tools["list_tasks"].output_schema
        assert "hint" in list_schema["properties"]
        assert "hint" not in list_schema["required"]
        items = list_schema["properties"]["items"]["items"]
        assert items["properties"]["key"]["type"] == "string"
        assert "title" in items["properties"]
        # Concise capability makes fields optional at the item root.
        assert "required" not in items
        project_items = tools["list_projects"].output_schema["properties"]["items"]["items"]
        assert "name" in project_items["properties"]
        # Non-detail schema keeps required fields on its root model.
        assert "required" in tools["create_task"].output_schema

    def test_output_catalog_covers_all_tools(self):
        tools = _all_tools()
        covered = (
            set(outputs.LIST_ITEM_MODELS)
            | set(outputs.MODEL_OUTPUTS)
            | set(outputs.CUSTOM_OUTPUTS)
            | set(outputs.UNION_OUTPUTS)
        )
        missing = (
            set(tools)
            - covered
            - {
                "delete_task",
                "delete_attachment",
                "delete_automation_rule",
                "delete_workspace_automation_rule",
                "delete_board",
                "delete_comment",
                "delete_notification_mute",
                "delete_dashboard",
                "delete_dashboard_widget",
                "delete_project",
                "delete_project_template",
                "delete_saved_filter",
                "delete_status",
                "delete_task_recurrence",
                "delete_task_relation",
                "delete_task_template",
                "delete_webhook",
                "delete_workspace",
                "delete_workspace_custom_field",
                "disable_project_custom_field",
                "remove_project_member",
                "remove_task_assignee",
                "remove_task_tag",
                "remove_task_watcher",
                "remove_workspace_member",
                "remove_comment_reaction",
                "clear_default_dashboard",
                "clear_default_saved_filter",
                "delete_time_entry",
                "add_task_tag",
                "add_task_watcher",
                "add_task_assignee",
                "set_primary_assignee",
                "search_tools",
                "get_tool_details",
                "revoke_share_link",
                "revoke_guest",
            }
        )
        assert not missing


class TestToolSelectionAndCatalog:
    def test_catalog_has_one_entry_per_tool(self):
        tools = _all_tools()
        assert set(toolsets.TOOL_TOOLSET) == set(tools)
        assert toolsets.parse_toolset_filter("all") is None
        assert toolsets.parse_toolset_filter(" Tasks,projects ") == ("tasks", "projects")
        assert toolsets.parse_tool_filter("list_tasks, search_tools") == (
            "list_tasks",
            "search_tools",
        )
        with pytest.raises(RuntimeError, match="DISPATCH_TOOLSETS"):
            toolsets.parse_toolset_filter("tasks,nope")
        with pytest.raises(RuntimeError, match="DISPATCH_TOOLSETS"):
            toolsets.parse_toolset_filter("all,nope")
        with pytest.raises(RuntimeError) as bad_tool:
            toolsets.parse_tool_filter("list_task")
        assert "DISPATCH_TOOLS" in str(bad_tool.value)
        assert "list_tasks" in str(bad_tool.value)
        assert "search_tools" in str(bad_tool.value)
        with pytest.raises(RuntimeError) as bad_toolset:
            toolsets.parse_toolset_filter("tasks,nope")
        assert "automations" in str(bad_toolset.value)

    def test_inbox_unread_count_lives_in_the_inbox_toolset(self):
        _all_tools()
        assert toolsets.toolset_for("get_inbox_unread_count") == "inbox"
        runtime.configure_tool_scope(("inbox",), None)
        names = {tool.name for tool in runtime.list_exposed_tools()}
        assert {"list_inbox", "get_inbox_unread_count"} <= names
        assert "get_notification_preferences" not in names

    def test_settings_parse_tool_scope_and_reject_unknown(self):
        base = {
            "DISPATCH_URL": "https://dispatch.invalid",
            "DISPATCH_API_TOKEN": "secret",
        }
        settings = server.load_settings(base)
        assert settings.toolsets is None and settings.tools is None
        scoped = server.load_settings(
            {**base, "DISPATCH_TOOLSETS": "tasks, dashboards", "DISPATCH_TOOLS": "list_tasks"}
        )
        assert scoped.toolsets == ("tasks", "dashboards")
        assert scoped.tools == ("list_tasks",)
        assert server.load_settings({**base, "DISPATCH_TOOLSETS": "all"}).toolsets is None
        with pytest.raises(RuntimeError, match="DISPATCH_TOOLSETS"):
            server.load_settings({**base, "DISPATCH_TOOLSETS": "bogus"})
        with pytest.raises(RuntimeError, match="DISPATCH_TOOLS"):
            server.load_settings({**base, "DISPATCH_TOOLS": "bogus_tool"})

    def test_search_tools_finds_ranks_and_bounds(self):
        _all_tools()
        result = call_tool("search_tools", {"query": "delete task", "limit": 5})
        content = result.structured_content
        assert "<untrusted-dispatch-content>" not in str(content)
        names = [item["name"] for item in content["tools"]]
        assert "delete_task" in names
        assert content["returned_count"] == len(content["tools"]) <= 5
        assert content["has_more"] is True
        assert "limit" in content["hint"]
        delete = next(item for item in content["tools"] if item["name"] == "delete_task")
        assert delete["destructive"] is True and delete["read_only"] is False
        tasks_only = call_tool(
            "search_tools", {"query": "delete task", "toolset": "tasks", "limit": 5}
        ).structured_content
        assert tasks_only["tools"]
        assert all(item["toolset"] == "tasks" for item in tasks_only["tools"])

        repeat = call_tool("search_tools", {"query": "delete task", "limit": 5})
        assert repeat.structured_content == content

        dashboards = call_tool(
            "search_tools", {"query": "dashboard", "toolset": "dashboards", "limit": 50}
        ).structured_content
        assert dashboards["tools"]
        assert all(item["toolset"] == "dashboards" for item in dashboards["tools"])

        empty = call_tool("search_tools", {"query": "zzzzzznotfound"})
        assert empty.structured_content["total_count"] == 0
        assert "hint" in empty.structured_content

    def test_search_tools_rejects_blank_query_and_unknown_toolset(self):
        _all_tools()
        with pytest.raises(Exception) as blank:
            call_tool("search_tools", {"query": "   "})
        assert "INVALID_INPUT" in str(blank.value)
        with pytest.raises(Exception) as bad:
            call_tool("search_tools", {"query": "task", "toolset": "nope"})
        assert "INVALID_INPUT" in str(bad.value)

    def test_approval_tools_are_typed_catalogued_and_scoped(self):
        tools = _all_tools()
        approval_names = {
            name for name, tool in tools.items() if toolsets.toolset_for(name) == "approvals"
        }
        assert approval_names == {
            "get_task_approval",
            "list_approvals",
            "request_task_approval",
            "decide_task_approval",
            "cancel_task_approval",
        }
        assert len(toolsets.KNOWN_TOOLSETS) == 24
        assert "approvals" in toolsets.KNOWN_TOOLSETS
        for name in approval_names:
            assert "DictOutput" not in str(tools[name].output_schema.get("title", "")), name
        assert tools["get_task_approval"].output_schema["title"] == "TaskApprovalRead"
        assert tools["request_task_approval"].output_schema["title"] == "TaskApprovalRead"
        list_schema = tools["list_approvals"].output_schema
        assert list_schema["properties"]["items"]["items"]["title"] == "ApprovalListItemRead"
        assert "detail" in tools["get_task_approval"].input_schema["properties"]
        assert "detail" in tools["list_approvals"].input_schema["properties"]
        assert "detail" not in tools["request_task_approval"].input_schema["properties"]

        runtime.configure_tool_scope(("approvals",), None)
        scoped = _all_tools()
        assert approval_names <= set(scoped)
        assert "list_tasks" not in scoped
        found = call_tool(
            "search_tools", {"query": "task approval", "toolset": "approvals", "limit": 50}
        ).structured_content
        assert "get_task_approval" in [item["name"] for item in found["tools"]]
        detail = call_tool("get_tool_details", {"name": "list_approvals"}).structured_content
        assert detail["toolset"] == "approvals"
        assert detail["annotations"]["read_only_hint"] is True

    def test_automation_tools_are_typed_catalogued_and_scoped(self):
        tools = _all_tools()
        automation_names = {
            name for name, tool in tools.items() if toolsets.toolset_for(name) == "automations"
        }
        assert automation_names == {
            "get_automation_catalog",
            "list_automation_rules",
            "get_automation_rule",
            "list_automation_runs",
            "get_automation_run",
            "list_workspace_automation_rules",
            "get_workspace_automation_rule",
            "dry_run_automation_rule",
            "create_automation_rule",
            "update_automation_rule",
            "delete_automation_rule",
            "duplicate_automation_rule",
            "run_automation_rule",
            "retry_automation_run",
            "create_workspace_automation_rule",
            "update_workspace_automation_rule",
            "delete_workspace_automation_rule",
        }
        assert len(automation_names) == 17
        for name in automation_names:
            assert "DictOutput" not in str(tools[name].output_schema.get("title", "")), name
        assert tools["get_automation_catalog"].output_schema["title"] == "AutomationCatalogRead"
        assert tools["dry_run_automation_rule"].output_schema["title"] == "AutomationDryRunRead"
        list_schema = tools["list_automation_rules"].output_schema
        assert list_schema["properties"]["items"]["items"]["title"] == "AutomationRuleRead"
        assert "detail" in tools["get_automation_catalog"].input_schema["properties"]
        assert "detail" not in tools["create_automation_rule"].input_schema["properties"]

        runtime.configure_tool_scope(("automations",), None)
        scoped = _all_tools()
        assert automation_names <= set(scoped)
        assert "list_tasks" not in scoped
        found = call_tool(
            "search_tools", {"query": "automation rule", "toolset": "automations", "limit": 50}
        ).structured_content
        assert "create_automation_rule" in [item["name"] for item in found["tools"]]
        detail = call_tool(
            "get_tool_details", {"name": "dry_run_automation_rule"}
        ).structured_content
        assert detail["toolset"] == "automations"
        assert detail["annotations"]["read_only_hint"] is True

    def test_automation_detail_and_bounded_pagination(self):
        _all_tools()
        rule = {
            "id": 3,
            "name": "Escalate overdue",
            "trigger": "task.overdue",
            "actions": [{"type": "add_comment"}],
            "conditions": {"match": "all", "items": []},
            "trigger_config": {"due_within_days": 2},
            "is_enabled": True,
            "version": 2,
        }
        client = FakeClient(
            [
                make_response(rule),
                make_response(rule),
                make_response({"items": [{"id": i} for i in range(25)]}),
                make_response({"items": [{"id": i} for i in range(3)]}),
            ]
        )
        runtime.set_client(client)
        concise = call_tool(
            "get_automation_rule", {"project_id": 11, "rule_id": 3, "detail": "concise"}
        ).structured_content
        detailed = call_tool(
            "get_automation_rule", {"project_id": 11, "rule_id": 3, "detail": "detailed"}
        ).structured_content
        assert concise["id"] == 3 and concise["trigger"] == "task.overdue"
        for dropped in ("actions", "conditions", "trigger_config"):
            assert dropped not in concise and dropped in detailed

        rules = call_tool("list_automation_rules", {"project_id": 11}).structured_content
        assert rules["returned_count"] == 20
        assert rules["has_more"] is True
        assert "page=2" in rules["hint"]

        runs = call_tool("list_automation_runs", {"rule_id": 3}).structured_content
        assert runs["returned_count"] == 3
        # list_automation_runs is offset paginated: default limit 20 + probe = 21.
        assert client.calls[-1].params == {"offset": 0, "limit": 21}

    def test_get_tool_details_returns_schema_and_annotations(self):
        _all_tools()
        result = call_tool("get_tool_details", {"name": "list_tasks"})
        content = result.structured_content
        assert content["name"] == "list_tasks"
        assert content["toolset"] == "tasks"
        assert content["annotations"]["read_only_hint"] is True
        assert "list_tasks" in content["title"].lower() or content["title"] == "List tasks"
        assert content["input_schema"]["properties"]["project_id"]["type"] == "integer"
        assert "properties" in content["output_schema"]
        with pytest.raises(Exception) as missing:
            call_tool("get_tool_details", {"name": "not_a_tool"})
        assert "NOT_FOUND" in str(missing.value)

    def test_toolset_filter_hides_tools_from_list_call_and_meta(self):
        _all_tools()
        runtime.configure_tool_scope(("tasks",), None)
        tools = _all_tools()
        names = set(tools)
        assert "list_tasks" in names
        assert "search_tools" in names and "get_tool_details" in names
        assert "list_projects" not in names
        assert "create_dashboard" not in names
        with pytest.raises(Exception) as hidden:
            call_tool("list_projects", {})
        assert "Unknown tool" in str(hidden.value)

        found = call_tool("search_tools", {"query": "projects"}).structured_content
        assert "list_projects" not in [item["name"] for item in found["tools"]]
        with pytest.raises(Exception) as hidden_detail:
            call_tool("get_tool_details", {"name": "list_projects"})
        assert "NOT_FOUND" in str(hidden_detail.value)

    def test_tool_filter_intersects_with_toolsets(self):
        _all_tools()
        runtime.configure_tool_scope(None, ("list_tasks", "get_task"))
        names = {
            tool.name
            for tool in runtime.mcp._tool_manager.list_tools()
            if runtime.tool_is_exposed(tool.name)
        }
        assert names == {"list_tasks", "get_task", "search_tools", "get_tool_details"}
        runtime.configure_tool_scope(("projects",), ("list_tasks",))
        names = {
            tool.name
            for tool in runtime.mcp._tool_manager.list_tools()
            if runtime.tool_is_exposed(tool.name)
        }
        assert names == {"search_tools", "get_tool_details"}


class TestToolSelectionAndCatalogReadOnly:
    def test_read_only_hides_registered_writes_from_discovery(self):
        _all_tools()
        runtime.set_read_only(True)
        try:
            tools = {t.name for t in asyncio.run(runtime.mcp.list_tools())}
            assert "list_tasks" in tools
            assert "search_tools" in tools
            assert "delete_task" not in tools
            assert "create_task" not in tools
            found = call_tool(
                "search_tools", {"query": "delete task", "limit": 50}
            ).structured_content
            assert "delete_task" not in [item["name"] for item in found["tools"]]
            with pytest.raises(Exception) as hidden:
                call_tool("delete_task", {"task_id": 5})
            assert "Unknown tool" in str(hidden.value)
        finally:
            runtime.set_read_only(False)

    def test_register_helpers_applies_toolset_filter_in_subprocess(self):
        root = Path(__file__).resolve().parents[1]
        code = (
            "import asyncio\n"
            "from dispatch_mcp import runtime, server\n"
            "settings = server.load_settings()\n"
            "server.register_helpers(settings.read_only, toolset_filter=settings.toolsets, "
            "tool_filter=settings.tools)\n"
            "tools = asyncio.run(runtime.mcp.list_tools())\n"
            "print(chr(10).join(sorted(t.name for t in tools)))\n"
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"DISPATCH_READ_ONLY", "DISPATCH_TOOLSETS", "DISPATCH_TOOLS"}
        }
        env.update(
            {
                "DISPATCH_URL": "https://dispatch.invalid",
                "DISPATCH_API_TOKEN": "secret",
                "DISPATCH_TOOLSETS": "projects",
            }
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
        names = {line for line in result.stdout.splitlines() if line.strip()}
        assert {"list_projects", "get_project", "list_project_members"} <= names
        assert {"search_tools", "get_tool_details"} <= names
        assert "list_tasks" not in names
        assert "create_project" not in names
        assert "delete_project" not in names


class TestStructuredErrors:
    def test_real_client_429_and_422_wire_details(self):
        from dispatch_client.testing import make_response as client_response

        _all_tools()
        client, transport = _real_client(
            [
                client_response(
                    429,
                    {"code": "rate_limited", "detail": "slow down"},
                    headers={"Retry-After": "7"},
                ),
                client_response(
                    422,
                    {
                        "code": "validation_error",
                        "detail": "Request validation failed.",
                        "errors": [
                            {"field": "name", "code": "missing", "detail": "Field required"}
                        ],
                    },
                ),
            ]
        )
        runtime.set_client(client)
        rate = _run_handler("list_workspaces", {})
        assert rate.is_error is True
        assert rate.structured_content["code"] == "RATE_LIMITED"
        assert rate.structured_content["retry_after_seconds"] == 7
        assert rate.structured_content["retryable"] is True
        assert "retry_after_seconds" in rate.structured_content["hint"]
        assert rate.structured_content["query_id"]

        invalid = _run_handler("list_workspaces", {})
        assert invalid.is_error is True
        assert invalid.structured_content["code"] == "INVALID_INPUT"
        assert invalid.structured_content["fields"] == {"name": ["Field required"]}
        assert len(transport.requests) == 2

    def test_error_details_defaults(self):
        error = DispatchMcpError("RATE_LIMITED", "slow down", retry_after_seconds=7)
        details = error.details()
        assert details["code"] == "RATE_LIMITED"
        assert details["retryable"] is True
        assert details["retry_after_seconds"] == 7
        assert "retry_after_seconds" in details["hint"]
        assert "fields" not in details

    def test_http_429_carries_retry_after_and_422_carries_fields(self):
        rate = make_response(
            {"code": "rate_limited", "detail": "Too many requests."},
            status=429,
            headers={"Retry-After": "9"},
        )
        exc = httpx.HTTPStatusError("429", request=rate.request, response=rate)
        mapped = runtime.dispatch_error_from_http(exc)
        assert mapped.code == "RATE_LIMITED"
        assert mapped.retryable is True
        assert mapped.retry_after_seconds == 9

        invalid = make_response(
            {
                "code": "validation_error",
                "detail": "Request validation failed.",
                "errors": [
                    {"field": "title", "code": "missing", "detail": "Field required"},
                    {"field": "title", "code": "empty", "detail": "Must not be empty"},
                ],
            },
            status=422,
        )
        exc2 = httpx.HTTPStatusError("422", request=invalid.request, response=invalid)
        mapped2 = runtime.dispatch_error_from_http(exc2)
        assert mapped2.code == "INVALID_INPUT"
        assert mapped2.fields == {"title": ["Field required", "Must not be empty"]}
        assert mapped2.details()["fields"]["title"] == ["Field required", "Must not be empty"]

    def test_coded_tool_error_details_include_query_id(self):
        _all_tools()
        runtime.set_client(FakeClient())
        with pytest.raises(Exception) as caught:
            call_tool("update_task", {"task_id": 5})
        details = error_details(caught.value)
        assert details["code"] == "INVALID_INPUT"
        assert details["retryable"] is False
        assert "hint" in details
        assert details.get("query_id") and len(details["query_id"]) == 12

    def test_wire_handler_returns_structured_content_for_errors(self):
        _all_tools()
        result = _run_handler("list_tasks", {})
        assert result.is_error is True
        assert result.structured_content["code"] == "INVALID_INPUT"
        assert "project_id" in result.structured_content["fields"]
        assert result.structured_content["hint"]

        runtime.set_client(
            FakeClient(
                [
                    make_response(
                        {"code": "rate_limited", "detail": "Too many requests."},
                        status=429,
                        headers={"Retry-After": "5"},
                    )
                ]
            )
        )
        rate = _run_handler("list_workspaces", {})
        assert rate.is_error is True
        assert rate.structured_content["code"] == "RATE_LIMITED"
        assert rate.structured_content["retry_after_seconds"] == 5
        assert rate.structured_content["retryable"] is True

        runtime.configure_tool_scope(("projects",), None)
        hidden = _run_handler("list_tasks", {"project_id": 1})
        assert hidden.is_error is True
        assert hidden.structured_content["code"] == "NOT_FOUND"
        assert "Unknown tool" in hidden.content[0].text
        runtime.reset_tool_scope()

    def test_wire_handler_success_keeps_structured_content(self):
        _all_tools()
        result = _run_handler("search_tools", {"query": "task", "limit": 1})
        assert result.is_error is False
        assert result.structured_content["returned_count"] == 1

    def test_read_only_allows_only_explicit_non_mutating_dry_run_post(self):
        from dispatch_client.testing import make_response as client_response

        from dispatch_mcp.plugins import is_read_only_safe_request

        _all_tools()
        client, transport = _real_client(
            [
                client_response(
                    200,
                    {
                        "rule_id": 3,
                        "matched": True,
                        "score": 1.0,
                        "conditions": [],
                        "actions": [],
                    },
                )
            ]
        )
        runtime.set_read_only(True)
        runtime.set_client(client)
        try:
            names = {tool.name for tool in runtime.list_exposed_tools()}
            assert "dry_run_automation_rule" in names
            assert runtime.tool_is_exposed("dry_run_automation_rule") is True
            result = _run_handler("dry_run_automation_rule", {"rule_id": 3})
            assert result.is_error is False
            assert result.structured_content["rule_id"] == 3
            assert len(transport.requests) == 1
            request = transport.requests[0]
            assert request.method == "POST"
            assert request.url.endswith("/automation-rules/3/dry-run")

            with pytest.raises(DispatchMcpError) as blocked:
                client.request_response("POST", "/automation-rules/3/run")
            assert blocked.value.code == "READ_ONLY"
            assert len(transport.requests) == 1
        finally:
            runtime.set_read_only(False)

        assert is_read_only_safe_request(
            method="POST", path="/automation-rules/12/dry-run", operation_id=None
        )
        assert is_read_only_safe_request(
            method="post", path="/whatever", operation_id="automation_rules.dry_run"
        )
        for method, path, operation in (
            ("POST", "/automation-rules/3/run", "automation_rules.run"),
            ("POST", "/automation-rules/0/dry-run", None),
            ("PATCH", "/automation-rules/3/dry-run", None),
            ("DELETE", "/automation-rules/3/dry-run", None),
            ("POST", "/projects/1/tasks/bulk", "mcp.tasks.bulk"),
        ):
            assert not is_read_only_safe_request(method=method, path=path, operation_id=operation)


class TestContextResourcesAndPrompts:
    def test_resources_are_static_and_readable(self):
        resources = asyncio.run(runtime.mcp.list_resources())
        uris = {str(resource.uri) for resource in resources}
        assert uris == {
            "dispatch://guides/tools",
            "dispatch://guides/workflows",
            "dispatch://guides/errors",
        }
        contents = asyncio.run(runtime.mcp.read_resource("dispatch://guides/tools"))
        text = "".join(item.content for item in contents)
        assert "search_tools" in text
        assert 'detail="concise"' in text
        assert "untrusted" in text.lower()
        error_guide = "".join(
            item.content
            for item in asyncio.run(runtime.mcp.read_resource("dispatch://guides/errors"))
        )
        assert "structuredContent" in error_guide
        assert "isError=true" in error_guide
        assert "is_error=true" not in error_guide
        assert "dry_run_automation_rule" in text

    def test_prompts_are_user_invoked_and_validate_arguments(self):
        prompts = asyncio.run(runtime.mcp.list_prompts())
        assert {prompt.name for prompt in prompts} == {
            "draft_task",
            "project_review",
            "standup_summary",
            "triage_inbox",
        }
        triage = asyncio.run(runtime.mcp.get_prompt("triage_inbox", {"focus": "bugs"}))
        text = triage.messages[0].content.text
        assert "list_inbox" in text and "detail='concise'" in text and "bugs" in text
        review = asyncio.run(runtime.mcp.get_prompt("project_review", {"project_id": 11}))
        review_text = review.messages[0].content.text
        assert "11" in review_text and "list_tasks" in review_text
        with pytest.raises(ValueError):
            asyncio.run(runtime.mcp.get_prompt("project_review", {"project_id": 0}))
