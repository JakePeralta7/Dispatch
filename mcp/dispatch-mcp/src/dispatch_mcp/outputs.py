"""Typed output schemas for every MCP tool.

The MCP SDK derives an untyped `DictOutput` schema from helpers annotated
`dict[str, Any]`. This module maps every tool to a real output model: the
shared dispatch-client wire models for entity responses, typed list envelopes
for paginated tools, and explicit TypedDicts for composed exports. Where a
tool has a `detail` argument, root `required` lists are dropped because
concise mode intentionally omits heavy fields.
"""

from __future__ import annotations

from typing import Any

from dispatch_client import models as dm
from pydantic import TypeAdapter

from dispatch_mcp.results import (
    DashboardCsvResult,
    DeletedResult,
    ExportProjectResult,
    ExportWorkspaceResult,
    ListResult,
    TimeCsvResult,
)

_REF_TEMPLATE = "#/$defs/{model}"

LIST_ITEM_MODELS: dict[str, Any] = {
    "list_approvals": dm.ApprovalListItemRead,
    "list_automation_rules": dm.AutomationRuleRead,
    "list_automation_runs": dm.AutomationRunRead,
    "list_workspace_automation_rules": dm.AutomationRuleRead,
    "list_boards": dm.BoardRead,
    "list_dashboards": dm.DashboardRead,
    "list_form_submissions": dm.FormSubmissionRead,
    "list_goals": dm.GoalSummaryRead,
    "list_guests": dm.GuestRead,
    "list_portfolios": dm.PortfolioRead,
    "list_forms": dm.FormRead,
    "list_inbox": dm.InboxEntryRead,
    "list_notification_mutes": dm.NotificationMuteRead,
    "list_project_activity": dm.ActivityRead,
    "list_project_custom_fields": dm.ProjectCustomFieldRead,
    "list_project_members": dm.ProjectMemberRead,
    "list_project_status_updates": dm.StatusUpdateRead,
    "list_project_templates": dm.ProjectTemplateRead,
    "list_projects": dm.ProjectRead,
    "list_saved_filters": dm.SavedFilterRead,
    "list_share_links": dm.ShareLinkRead,
    "list_status_update_comments": dm.CommentRead,
    "list_statuses": dm.StatusRead,
    "list_tags": dm.TagRead,
    "list_task_activity": dm.ActivityRead,
    "list_task_attachments": dm.AttachmentRead,
    "list_task_comments": dm.CommentRead,
    "list_task_templates": dm.TaskTemplateRead,
    "list_tasks": dm.TaskRead,
    "list_webhook_deliveries": dm.WebhookDeliveryRead,
    "list_webhooks": dm.WebhookSubscriptionRead,
    "list_workspace_custom_fields": dm.CustomFieldRead,
    "list_workspace_members": dm.WorkspaceMemberRead,
    "list_workspaces": dm.WorkspaceRead,
    "list_time_entries": dm.TimeEntryRead,
    "list_timesheets": dm.TimesheetSummaryRead,
    "list_workload_capacities": dm.WorkloadCapacityRead,
    "search": dm.SearchResultRead,
}

CUSTOM_OUTPUTS: dict[str, Any] = {
    "delete_form": DeletedResult,
    "revoke_form_token": DeletedResult,
    "delete_project_resource": DeletedResult,
    "delete_project_status_update": DeletedResult,
    "delete_status_update_comment": DeletedResult,
    "export_dashboard_csv": DashboardCsvResult,
    "export_project": ExportProjectResult,
    "export_workspace": ExportWorkspaceResult,
    "reorder_project_resources": dm.ItemsProjectResourceRead,
    "delete_goal": DeletedResult,
    "delete_portfolio": DeletedResult,
    "unlink_goal_project": DeletedResult,
    "unlink_goal_task": DeletedResult,
    "unlink_portfolio_project": DeletedResult,
    "export_timesheet_csv": TimeCsvResult,
    "export_project_time_csv": TimeCsvResult,
    "clear_workload_capacity": DeletedResult,
}

MODEL_OUTPUTS: dict[str, Any] = {
    "add_comment_reaction": dm.CommentReactionRead,
    "cancel_task_approval": dm.TaskApprovalRead,
    "create_automation_rule": dm.AutomationRuleRead,
    "create_workspace_automation_rule": dm.AutomationRuleRead,
    "dry_run_automation_rule": dm.AutomationDryRunRead,
    "duplicate_automation_rule": dm.AutomationRuleRead,
    "get_automation_catalog": dm.AutomationCatalogRead,
    "get_automation_rule": dm.AutomationRuleRead,
    "get_task_approval": dm.TaskApprovalRead,
    "get_automation_run": dm.AutomationRunRead,
    "get_workspace_automation_rule": dm.AutomationRuleRead,
    "retry_automation_run": dm.AutomationRunRead,
    "run_automation_rule": dm.AutomationRunRead,
    "update_automation_rule": dm.AutomationRuleRead,
    "update_workspace_automation_rule": dm.AutomationRuleRead,
    "add_project_member": dm.ProjectMemberRead,
    "add_workspace_member": dm.WorkspaceMemberRead,
    "archive_project": dm.ProjectRead,
    "bulk_update_tasks": dm.BulkTaskResult,
    "create_board": dm.BoardRead,
    "create_comment": dm.CommentRead,
    "create_dashboard": dm.DashboardDetailRead,
    "create_goal": dm.GoalRead,
    "create_portfolio": dm.PortfolioDetailRead,
    "get_goal": dm.GoalRead,
    "get_portfolio": dm.PortfolioDetailRead,
    "get_strategy_map": dm.StrategyMapRead,
    "link_goal_project": dm.GoalRead,
    "link_goal_task": dm.GoalRead,
    "link_portfolio_project": dm.PortfolioDetailRead,
    "update_goal": dm.GoalRead,
    "update_portfolio": dm.PortfolioDetailRead,
    "get_project_workload": dm.WorkloadRead,
    "get_workspace_workload": dm.WorkloadRead,
    "get_workload_settings": dm.WorkloadSettingRead,
    "update_workload_settings": dm.WorkloadSettingRead,
    "set_workload_capacity": dm.WorkloadCapacityRead,
    "create_form": dm.FormCreated,
    "create_share_link": dm.ShareLinkCreated,
    "create_dashboard_widget": dm.DashboardWidgetRead,
    "create_notification_mute": dm.NotificationMuteRead,
    "create_project": dm.ProjectRead,
    "create_project_template": dm.ProjectTemplateRead,
    "create_saved_filter": dm.SavedFilterRead,
    "create_status": dm.StatusRead,
    "create_task": dm.TaskRead,
    "create_task_relation": dm.RelationRead,
    "create_task_template": dm.TaskTemplateRead,
    "create_webhook": dm.WebhookSubscriptionCreated,
    "create_workspace": dm.WorkspaceRead,
    "create_workspace_custom_field": dm.CustomFieldRead,
    "duplicate_task": dm.TaskRead,
    "enable_project_custom_field": dm.ProjectCustomFieldRead,
    "get_dashboard": dm.DashboardDetailRead,
    "get_form": dm.FormRead,
    "get_guest": dm.GuestRead,
    "get_share_link": dm.ShareLinkRead,
    "get_form_submission": dm.FormSubmissionRead,
    "get_dashboard_data": dm.DashboardDataRead,
    "get_inbox_unread_count": dm.InboxUnreadCount,
    "get_me": dm.UserRead,
    "get_notification_preferences": dm.NotificationPreferenceRead,
    "add_project_resource": dm.ProjectResourceRead,
    "add_status_update_comment": dm.CommentRead,
    "create_project_status_update": dm.StatusUpdateRead,
    "get_project": dm.ProjectRead,
    "get_project_overview": dm.ProjectOverviewRead,
    "get_project_status_update": dm.StatusUpdateRead,
    "get_project_dashboard": dm.DashboardDataRead,
    "get_project_template": dm.ProjectTemplateDetailRead,
    "get_saved_filter": dm.SavedFilterRead,
    "get_task": dm.TaskDetailRead,
    "get_task_by_key": dm.TaskKeyRead,
    "get_task_recurrence": dm.RecurrenceRead,
    "get_task_template": dm.TaskTemplateRead,
    "get_webhook": dm.WebhookSubscriptionRead,
    "get_webhook_delivery": dm.WebhookDeliveryDetail,
    "get_workspace": dm.WorkspaceRead,
    "get_workspace_custom_field": dm.CustomFieldRead,
    "import_project": dm.ProjectImportRead,
    "invite_guest": dm.GuestRead,
    "import_tasks": dm.ProjectImportRead,
    "instantiate_project_template": dm.ProjectTemplateInstantiateRead,
    "instantiate_task_template": dm.TaskTemplateInstantiateRead,
    "mark_all_inbox_read": dm.InboxMarkResult,
    "mark_inbox_read": dm.InboxMarkResult,
    "move_task": dm.TaskRead,
    "replay_webhook_delivery": dm.WebhookDeliveryRead,
    "resolve_comment": dm.CommentRead,
    "restore_task": dm.TaskRead,
    "set_default_dashboard": dm.DashboardRead,
    "set_default_saved_filter": dm.SavedFilterRead,
    "set_task_recurrence": dm.RecurrenceRead,
    "test_webhook": dm.WebhookDeliveryRead,
    "unresolve_comment": dm.CommentRead,
    "update_board": dm.BoardRead,
    "update_comment": dm.CommentRead,
    "update_dashboard": dm.DashboardDetailRead,
    "update_form": dm.FormRead,
    "update_guest": dm.GuestRead,
    "regenerate_form_token": dm.FormTokenRead,
    "submit_form": dm.FormSubmissionRead,
    "update_dashboard_widget": dm.DashboardWidgetRead,
    "update_notification_preferences": dm.NotificationPreferenceRead,
    "update_project": dm.ProjectRead,
    "update_project_custom_field": dm.ProjectCustomFieldRead,
    "update_project_overview": dm.ProjectOverviewRead,
    "update_project_resource": dm.ProjectResourceRead,
    "update_project_status_update": dm.StatusUpdateRead,
    "update_status_update_comment": dm.CommentRead,
    "update_project_member": dm.ProjectMemberRead,
    "update_project_template": dm.ProjectTemplateRead,
    "update_saved_filter": dm.SavedFilterRead,
    "update_status": dm.StatusRead,
    "update_task": dm.TaskRead,
    "update_task_template": dm.TaskTemplateRead,
    "update_webhook": dm.WebhookSubscriptionRead,
    "update_workspace": dm.WorkspaceRead,
    "update_workspace_custom_field": dm.CustomFieldRead,
    "update_workspace_member": dm.WorkspaceMemberRead,
    "decide_task_approval": dm.TaskApprovalRead,
    "request_task_approval": dm.TaskApprovalRead,
    "create_time_entry": dm.TimeEntryRead,
    "get_time_entry": dm.TimeEntryRead,
    "get_task_time_summary": dm.TaskTimeSummaryRead,
    "get_running_timer": dm.RunningTimerRead,
    "get_timesheet": dm.TimesheetRead,
    "start_timer": dm.TimeEntryRead,
    "stop_timer": dm.TimeEntryRead,
    "stop_time_entry": dm.TimeEntryRead,
    "update_time_entry": dm.TimeEntryRead,
    "submit_timesheet": dm.TimesheetRead,
    "withdraw_timesheet": dm.TimesheetRead,
    "approve_timesheet": dm.TimesheetRead,
    "reject_timesheet": dm.TimesheetRead,
}

UNION_OUTPUTS: dict[str, tuple[Any, ...]] = {
    "bulk_delete_tasks": (dm.BulkTaskResult, DeletedResult),
    "rotate_webhook_secret": (dm.WebhookSubscriptionCreated, DeletedResult),
}


def _type_schema(tp: Any) -> dict[str, Any]:
    """Generate a JSON schema for a Pydantic model or TypedDict."""
    if isinstance(tp, type) and hasattr(tp, "model_json_schema"):
        return dict(tp.model_json_schema(ref_template=_REF_TEMPLATE))
    return dict(TypeAdapter(tp).json_schema(ref_template=_REF_TEMPLATE))


def _strip_root_required(schema: dict[str, Any]) -> dict[str, Any]:
    schema.pop("required", None)
    return schema


def _list_schema(item_type: Any, *, detail: bool) -> dict[str, Any]:
    schema = dict(TypeAdapter(ListResult).json_schema(ref_template=_REF_TEMPLATE))
    item_schema = _type_schema(item_type)
    defs = item_schema.pop("$defs", None)
    if detail:
        _strip_root_required(item_schema)
    schema["properties"] = dict(schema.get("properties", {}))
    schema["properties"]["items"] = {
        "title": "Items",
        "type": "array",
        "items": item_schema,
    }
    if defs:
        schema.setdefault("$defs", {}).update(defs)
    return schema


def _union_schema(tool: str, specs: tuple[Any, ...]) -> dict[str, Any]:
    branches: list[dict[str, Any]] = []
    defs: dict[str, Any] = {}
    for spec in specs:
        branch = _type_schema(spec)
        branch_defs = branch.pop("$defs", None)
        if branch_defs:
            defs.update(branch_defs)
        branches.append(branch)
    schema: dict[str, Any] = {
        "title": f"{tool}Result",
        "type": "object",
        "anyOf": branches,
    }
    if defs:
        schema["$defs"] = defs
    return schema


def output_schema_for(
    tool_name: str, default_schema: dict[str, Any] | None, *, detail: bool = False
) -> dict[str, Any] | None:
    """Return the typed output schema for a tool, preserving unknowns."""
    if tool_name in LIST_ITEM_MODELS:
        return _list_schema(LIST_ITEM_MODELS[tool_name], detail=detail)
    if tool_name in CUSTOM_OUTPUTS:
        schema = _type_schema(CUSTOM_OUTPUTS[tool_name])
        if detail:
            _strip_root_required(schema)
        return schema
    if tool_name in MODEL_OUTPUTS:
        schema = _type_schema(MODEL_OUTPUTS[tool_name])
        if detail:
            _strip_root_required(schema)
        return schema
    if tool_name in UNION_OUTPUTS:
        schema = _union_schema(tool_name, UNION_OUTPUTS[tool_name])
        if detail:
            for branch in schema["anyOf"]:
                _strip_root_required(branch)
        return schema
    # DeletedResult / SuccessResult / meta result TypedDicts already carry a
    # typed schema; fall back to the SDK-derived schema.
    return default_schema


__all__ = [
    "CUSTOM_OUTPUTS",
    "LIST_ITEM_MODELS",
    "MODEL_OUTPUTS",
    "UNION_OUTPUTS",
    "output_schema_for",
]
