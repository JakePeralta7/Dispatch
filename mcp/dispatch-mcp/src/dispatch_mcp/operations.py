"""The MCP's Dispatch operation table and route resolution.

Every Dispatch route the tool helpers call is resolved here. Routes that
already exist in ``dispatch-client``'s default table keep that table's
operation id; MCP-only routes use the ``mcp.<resource>.<action>`` namespace and
are appended with :meth:`dispatch_client.OperationRegistry.extend` (never by
forking the package). :class:`Operations` names the ids so helpers do not spell
strings inline.

The route table is derived from the client registry: the default table plus
the MCP-only declarations below, so there is exactly one source of method,
path and resource metadata.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote

from dispatch_client import Operation, Scope, default_registry
from dispatch_client.registry import OperationRegistry, path_placeholders
from pydantic import RootModel

__all__ = [
    "AnyJson",
    "Operations",
    "ResolvedRoute",
    "Route",
    "ROUTES",
    "build_registry",
    "match_path",
    "render_path",
    "resolve",
    "route",
]


class Operations:
    """Operation ids used by the MCP helpers (the ``Operations.X`` constants)."""

    # dispatch-client default table
    AUTH_ME = "auth.me"
    COMMENTS_CREATE = "comments.create"
    COMMENTS_LIST = "comments.list"
    PROJECTS_GET = "projects.get"
    STATUSES_LIST = "statuses.list"
    TASKS_ASSIGNEES_ADD = "tasks.assignees.add"
    TASKS_ASSIGNEES_REMOVE = "tasks.assignees.remove"
    TASKS_ASSIGNEES_SET_PRIMARY = "tasks.assignees.set_primary"
    TASKS_CREATE = "tasks.create"
    TASKS_DELETE = "tasks.delete"
    TASKS_GET = "tasks.get"
    TASKS_LIST = "tasks.list"
    TASKS_MOVE = "tasks.move"
    TASKS_UPDATE = "tasks.update"

    # MCP-only routes (registered by OperationRegistry.extend)
    ATTACHMENTS_DELETE = "mcp.attachments.delete"
    COMMENTS_DELETE = "mcp.comments.delete"
    COMMENTS_REACTIONS_ADD = "mcp.comments.reactions.add"
    COMMENTS_REACTIONS_REMOVE = "mcp.comments.reactions.remove"
    COMMENTS_RESOLVE = "mcp.comments.resolve"
    COMMENTS_UNRESOLVE = "mcp.comments.unresolve"
    COMMENTS_UPDATE = "mcp.comments.update"
    EXPORT_PROJECT = "mcp.export.project"
    INBOX_LIST = "mcp.inbox.list"
    INBOX_READ = "mcp.inbox.read"
    INBOX_READ_ALL = "mcp.inbox.read_all"
    # dispatch-client default table (E06)
    INBOX_UNREAD_COUNT = "inbox.unread_count"
    NOTIFICATION_MUTES_CREATE = "notifications.create_mute"
    NOTIFICATION_MUTES_DELETE = "notifications.delete_mute"
    NOTIFICATION_MUTES_LIST = "notifications.list_mutes"
    NOTIFICATION_PREFERENCES_GET = "notifications.get_preferences"
    NOTIFICATION_PREFERENCES_UPDATE = "notifications.update_preferences"
    PROJECTS_ACTIVITY_LIST = "mcp.projects.activity.list"
    PROJECTS_ARCHIVE = "mcp.projects.archive"
    PROJECTS_BOARDS_CREATE = "mcp.projects.boards.create"
    PROJECTS_BOARDS_DELETE = "mcp.projects.boards.delete"
    PROJECTS_BOARDS_LIST = "mcp.projects.boards.list"
    PROJECTS_BOARDS_UPDATE = "mcp.projects.boards.update"
    PROJECTS_CREATE = "mcp.projects.create"
    PROJECTS_CUSTOM_FIELDS_DISABLE = "mcp.projects.custom_fields.disable"
    PROJECTS_CUSTOM_FIELDS_ENABLE = "mcp.projects.custom_fields.enable"
    PROJECTS_CUSTOM_FIELDS_LIST = "mcp.projects.custom_fields.list"
    PROJECTS_CUSTOM_FIELDS_UPDATE = "mcp.projects.custom_fields.update"
    PROJECTS_DELETE = "mcp.projects.delete"
    PROJECTS_IMPORT = "mcp.projects.import"
    PROJECTS_LIST = "mcp.projects.list"
    PROJECTS_LIST_WORKSPACE = "mcp.projects.list_workspace"
    PROJECTS_MEMBERS_ADD = "mcp.projects.members.add"
    PROJECTS_MEMBERS_LIST = "mcp.projects.members.list"
    PROJECTS_MEMBERS_REMOVE = "mcp.projects.members.remove"
    PROJECTS_MEMBERS_UPDATE = "mcp.projects.members.update"
    PROJECTS_UPDATE = "mcp.projects.update"
    PROJECTS_WEBHOOKS_CREATE = "mcp.projects.webhooks.create"
    PROJECTS_WEBHOOKS_DELETE = "mcp.projects.webhooks.delete"
    PROJECTS_WEBHOOKS_DELIVERIES_GET = "mcp.projects.webhooks.deliveries.get"
    PROJECTS_WEBHOOKS_DELIVERIES_LIST = "mcp.projects.webhooks.deliveries.list"
    PROJECTS_WEBHOOKS_DELIVERIES_REPLAY = "mcp.projects.webhooks.deliveries.replay"
    PROJECTS_WEBHOOKS_GET = "mcp.projects.webhooks.get"
    PROJECTS_WEBHOOKS_LIST = "mcp.projects.webhooks.list"
    PROJECTS_WEBHOOKS_ROTATE_SECRET = "mcp.projects.webhooks.rotate_secret"
    PROJECTS_WEBHOOKS_TEST = "mcp.projects.webhooks.test"
    PROJECTS_WEBHOOKS_UPDATE = "mcp.projects.webhooks.update"
    PROJECT_TEMPLATES_CREATE = "project_templates.create"
    PROJECT_TEMPLATES_DELETE = "project_templates.delete"
    PROJECT_TEMPLATES_GET = "project_templates.get"
    PROJECT_TEMPLATES_INSTANTIATE = "project_templates.instantiate"
    PROJECT_TEMPLATES_LIST = "project_templates.list"
    PROJECT_TEMPLATES_UPDATE = "project_templates.update"
    SEARCH = "mcp.search"
    STATUSES_CREATE = "mcp.statuses.create"
    STATUSES_DELETE = "mcp.statuses.delete"
    STATUSES_UPDATE = "mcp.statuses.update"
    TAGS_LIST = "mcp.tags.list"
    TASKS_ACTIVITY_LIST = "mcp.tasks.activity.list"
    TASKS_ATTACHMENTS_LIST = "mcp.tasks.attachments.list"
    TASKS_BULK = "mcp.tasks.bulk"
    TASKS_DUPLICATE = "mcp.tasks.duplicate"
    TASKS_GET_BY_KEY = "mcp.tasks.get_by_key"
    # dispatch-client default table
    TASKS_RECURRENCE_DELETE = "tasks.delete_recurrence"
    TASKS_RECURRENCE_GET = "tasks.get_recurrence"
    TASKS_RECURRENCE_SET = "tasks.set_recurrence"
    TASKS_RELATIONS_CREATE = "mcp.tasks.relations.create"
    TASKS_RELATIONS_DELETE = "mcp.tasks.relations.delete"
    TASKS_RESTORE = "mcp.tasks.restore"
    TASKS_TAGS_ADD = "mcp.tasks.tags.add"
    TASKS_TAGS_REMOVE = "mcp.tasks.tags.remove"
    TASKS_WATCHERS_ADD = "mcp.tasks.watchers.add"
    TASKS_WATCHERS_REMOVE = "mcp.tasks.watchers.remove"
    TASK_TEMPLATES_CREATE = "task_templates.create"
    TASK_TEMPLATES_DELETE = "task_templates.delete"
    TASK_TEMPLATES_GET = "task_templates.get"
    TASK_TEMPLATES_INSTANTIATE = "task_templates.instantiate"
    TASK_TEMPLATES_LIST = "task_templates.list"
    TASK_TEMPLATES_UPDATE = "task_templates.update"
    PROJECTS_OVERVIEW_GET = "mcp.projects.overview.get"
    PROJECTS_OVERVIEW_UPDATE = "mcp.projects.overview.update"
    PROJECTS_OVERVIEW_RESOURCES_ADD = "mcp.projects.overview.resources.add"
    PROJECTS_OVERVIEW_RESOURCES_UPDATE = "mcp.projects.overview.resources.update"
    PROJECTS_OVERVIEW_RESOURCES_DELETE = "mcp.projects.overview.resources.delete"
    PROJECTS_OVERVIEW_RESOURCES_REORDER = "mcp.projects.overview.resources.reorder"
    PROJECTS_STATUS_UPDATES_LIST = "mcp.projects.status_updates.list"
    PROJECTS_STATUS_UPDATES_CREATE = "mcp.projects.status_updates.create"
    PROJECTS_STATUS_UPDATES_GET = "mcp.projects.status_updates.get"
    PROJECTS_STATUS_UPDATES_UPDATE = "mcp.projects.status_updates.update"
    PROJECTS_STATUS_UPDATES_DELETE = "mcp.projects.status_updates.delete"
    PROJECTS_STATUS_UPDATES_COMMENTS_LIST = "mcp.projects.status_updates.comments.list"
    PROJECTS_STATUS_UPDATES_COMMENTS_CREATE = "mcp.projects.status_updates.comments.create"
    PROJECTS_STATUS_UPDATES_COMMENTS_UPDATE = "mcp.projects.status_updates.comments.update"
    PROJECTS_STATUS_UPDATES_COMMENTS_DELETE = "mcp.projects.status_updates.comments.delete"
    WORKSPACES_CREATE = "mcp.workspaces.create"
    WORKSPACES_CUSTOM_FIELDS_CREATE = "mcp.workspaces.custom_fields.create"
    WORKSPACES_CUSTOM_FIELDS_DELETE = "mcp.workspaces.custom_fields.delete"
    WORKSPACES_CUSTOM_FIELDS_GET = "mcp.workspaces.custom_fields.get"
    WORKSPACES_CUSTOM_FIELDS_LIST = "mcp.workspaces.custom_fields.list"
    WORKSPACES_CUSTOM_FIELDS_UPDATE = "mcp.workspaces.custom_fields.update"
    WORKSPACES_DELETE = "mcp.workspaces.delete"
    WORKSPACES_GET = "mcp.workspaces.get"
    WORKSPACES_LIST = "mcp.workspaces.list"
    WORKSPACES_MEMBERS_ADD = "mcp.workspaces.members.add"
    WORKSPACES_MEMBERS_LIST = "mcp.workspaces.members.list"
    WORKSPACES_MEMBERS_REMOVE = "mcp.workspaces.members.remove"
    WORKSPACES_MEMBERS_UPDATE = "mcp.workspaces.members.update"
    WORKSPACES_UPDATE = "mcp.workspaces.update"


@dataclass(frozen=True, slots=True)
class Route:
    """One Dispatch endpoint the MCP may call."""

    operation_id: str
    method: str
    path: str
    resource: str

    @property
    def path_params(self) -> tuple[str, ...]:
        """The ``{placeholder}`` names in :attr:`path`, in order."""
        return _placeholders(self.path)


class AnyJson(RootModel[Any]):
    """Permissive response model for MCP-only routes.

    The MCP tools return Dispatch's JSON verbatim (dict envelopes, bare arrays,
    single objects), so extension operations must not narrow it through a
    generated wire model. ``RootModel[Any]`` validates any JSON value and
    ``model_dump(mode="json")`` returns it unchanged.
    """


@dataclass(frozen=True, slots=True)
class ResolvedRoute:
    """A concrete method+path resolved to an operation and its path values."""

    operation_id: str
    method: str
    path: str
    path_params: dict[str, str]


def _placeholders(template: str) -> tuple[str, ...]:
    names: list[str] = []
    for segment in template.split("/"):
        if segment.startswith("{") and segment.endswith("}") and len(segment) > 2:
            names.append(segment[1:-1])
    return tuple(names)


def match_path(template: str, path: str) -> dict[str, str] | None:
    """Match a concrete path against ``template``, returning its parameters.

    A ``{name}`` segment matches exactly one non-empty path segment; static
    segments must match literally. Captured values are unquoted, because
    callers build concrete paths with ``quote`` and the executor quotes path
    parameters again when it renders the operation path. Returns ``None``
    when the path does not match.
    """
    template_segments = template.split("/")
    path_segments = path.split("/")
    if len(template_segments) != len(path_segments):
        return None
    params: dict[str, str] = {}
    for wanted, given in zip(template_segments, path_segments, strict=True):
        if wanted.startswith("{") and wanted.endswith("}") and len(wanted) > 2:
            if not given:
                return None
            params[wanted[1:-1]] = unquote(given)
        elif wanted != given:
            return None
    return params


def resolve(method: str, path: str) -> ResolvedRoute | None:
    """Resolve a concrete method+path to a declared operation, if any.

    Static paths are reserved for their own methods: when ``path`` is a
    literal route, a different method returns ``None`` instead of capturing
    the literal segment as a path parameter (GET /projects/import must not
    resolve to GET /projects/{project_id}).
    """
    wanted = method.upper()
    static = tuple(
        declared for declared in ROUTES if declared.path == path and not declared.path_params
    )
    if static:
        for declared in static:
            if declared.method == wanted:
                return ResolvedRoute(
                    operation_id=declared.operation_id,
                    method=declared.method,
                    path=declared.path,
                    path_params={},
                )
        return None
    for declared in ROUTES:
        if declared.method != wanted:
            continue
        params = match_path(declared.path, path)
        if params is not None:
            return ResolvedRoute(
                operation_id=declared.operation_id,
                method=declared.method,
                path=declared.path,
                path_params=params,
            )
    return None


def route(operation_id: str) -> Route:
    """Return the declared route for ``operation_id`` or raise ``KeyError``."""
    for declared in ROUTES:
        if declared.operation_id == operation_id:
            return declared
    raise KeyError(f"unknown operation id: {operation_id!r}")


def render_path(template: str, path_params: dict[str, Any] | None = None) -> str:
    """Render ``template`` with quoted path parameter values."""
    params = path_params or {}
    rendered = template
    for name in _placeholders(template):
        if name not in params:
            raise ValueError(f"missing path parameter: {name!r}")
        rendered = rendered.replace("{" + name + "}", quote(str(params[name]), safe=""))
    return rendered


def _safe_method(method: str) -> bool:
    return method.upper() in {"GET", "HEAD", "OPTIONS", "TRACE"}


_EXTENSION_ROUTES: tuple[Route, ...] = (
    Route(Operations.WORKSPACES_LIST, "GET", "/workspaces", "workspaces"),
    Route(Operations.WORKSPACES_CREATE, "POST", "/workspaces", "workspaces"),
    Route(Operations.WORKSPACES_GET, "GET", "/workspaces/{workspace_id}", "workspaces"),
    Route(Operations.WORKSPACES_UPDATE, "PATCH", "/workspaces/{workspace_id}", "workspaces"),
    Route(Operations.WORKSPACES_DELETE, "DELETE", "/workspaces/{workspace_id}", "workspaces"),
    Route(
        Operations.WORKSPACES_MEMBERS_LIST,
        "GET",
        "/workspaces/{workspace_id}/members",
        "workspaces",
    ),
    Route(
        Operations.WORKSPACES_MEMBERS_ADD,
        "POST",
        "/workspaces/{workspace_id}/members",
        "workspaces",
    ),
    Route(
        Operations.WORKSPACES_MEMBERS_UPDATE,
        "PATCH",
        "/workspaces/{workspace_id}/members/{user_id}",
        "workspaces",
    ),
    Route(
        Operations.WORKSPACES_MEMBERS_REMOVE,
        "DELETE",
        "/workspaces/{workspace_id}/members/{user_id}",
        "workspaces",
    ),
    Route(
        Operations.WORKSPACES_CUSTOM_FIELDS_LIST,
        "GET",
        "/workspaces/{workspace_id}/custom-fields",
        "custom_fields",
    ),
    Route(
        Operations.WORKSPACES_CUSTOM_FIELDS_CREATE,
        "POST",
        "/workspaces/{workspace_id}/custom-fields",
        "custom_fields",
    ),
    Route(
        Operations.WORKSPACES_CUSTOM_FIELDS_GET,
        "GET",
        "/workspaces/{workspace_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    Route(
        Operations.WORKSPACES_CUSTOM_FIELDS_UPDATE,
        "PATCH",
        "/workspaces/{workspace_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    Route(
        Operations.WORKSPACES_CUSTOM_FIELDS_DELETE,
        "DELETE",
        "/workspaces/{workspace_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    Route(Operations.PROJECTS_LIST, "GET", "/projects", "projects"),
    Route(Operations.PROJECTS_UPDATE, "PATCH", "/projects/{project_id}", "projects"),
    Route(Operations.PROJECTS_DELETE, "DELETE", "/projects/{project_id}", "projects"),
    Route(
        Operations.PROJECTS_LIST_WORKSPACE,
        "GET",
        "/workspaces/{workspace_id}/projects",
        "projects",
    ),
    Route(
        Operations.PROJECTS_CREATE,
        "POST",
        "/workspaces/{workspace_id}/projects",
        "projects",
    ),
    # A large import can outlive the default 30s DISPATCH_TIMEOUT. The
    # operation is deliberately not retry_safe (the backend has no
    # idempotency key), so a timeout never replays it automatically; raise
    # DISPATCH_TIMEOUT for big archives and check the workspace before a
    # manual retry (README).
    Route(Operations.PROJECTS_IMPORT, "POST", "/projects/import", "projects"),
    Route(
        Operations.PROJECTS_MEMBERS_LIST,
        "GET",
        "/projects/{project_id}/members",
        "projects",
    ),
    Route(
        Operations.PROJECTS_MEMBERS_ADD,
        "POST",
        "/projects/{project_id}/members",
        "projects",
    ),
    Route(
        Operations.PROJECTS_MEMBERS_UPDATE,
        "PATCH",
        "/projects/{project_id}/members/{user_id}",
        "projects",
    ),
    Route(
        Operations.PROJECTS_MEMBERS_REMOVE,
        "DELETE",
        "/projects/{project_id}/members/{user_id}",
        "projects",
    ),
    Route(
        Operations.PROJECTS_CUSTOM_FIELDS_LIST,
        "GET",
        "/projects/{project_id}/custom-fields",
        "custom_fields",
    ),
    Route(
        Operations.PROJECTS_CUSTOM_FIELDS_ENABLE,
        "POST",
        "/projects/{project_id}/custom-fields",
        "custom_fields",
    ),
    Route(
        Operations.PROJECTS_CUSTOM_FIELDS_UPDATE,
        "PATCH",
        "/projects/{project_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    Route(
        Operations.PROJECTS_CUSTOM_FIELDS_DISABLE,
        "DELETE",
        "/projects/{project_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    Route(Operations.PROJECTS_ARCHIVE, "POST", "/projects/{project_id}/archive", "projects"),
    Route(
        Operations.PROJECTS_WEBHOOKS_LIST,
        "GET",
        "/projects/{project_id}/webhooks",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_CREATE,
        "POST",
        "/projects/{project_id}/webhooks",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_GET,
        "GET",
        "/projects/{project_id}/webhooks/{webhook_id}",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_UPDATE,
        "PATCH",
        "/projects/{project_id}/webhooks/{webhook_id}",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_DELETE,
        "DELETE",
        "/projects/{project_id}/webhooks/{webhook_id}",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_ROTATE_SECRET,
        "POST",
        "/projects/{project_id}/webhooks/{webhook_id}/rotate-secret",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_TEST,
        "POST",
        "/projects/{project_id}/webhooks/{webhook_id}/test",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_DELIVERIES_LIST,
        "GET",
        "/projects/{project_id}/webhooks/{webhook_id}/deliveries",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_DELIVERIES_GET,
        "GET",
        "/projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}",
        "webhooks",
    ),
    Route(
        Operations.PROJECTS_WEBHOOKS_DELIVERIES_REPLAY,
        "POST",
        "/projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/replay",
        "webhooks",
    ),
    Route(Operations.PROJECTS_ACTIVITY_LIST, "GET", "/projects/{project_id}/activity", "projects"),
    Route(Operations.EXPORT_PROJECT, "GET", "/projects/{project_id}/export", "export"),
    Route(Operations.PROJECTS_BOARDS_LIST, "GET", "/projects/{project_id}/boards", "boards"),
    Route(Operations.PROJECTS_BOARDS_CREATE, "POST", "/projects/{project_id}/boards", "boards"),
    Route(
        Operations.PROJECTS_BOARDS_UPDATE,
        "PATCH",
        "/projects/{project_id}/boards/{board_id}",
        "boards",
    ),
    Route(
        Operations.PROJECTS_BOARDS_DELETE,
        "DELETE",
        "/projects/{project_id}/boards/{board_id}",
        "boards",
    ),
    Route(Operations.STATUSES_CREATE, "POST", "/projects/{project_id}/statuses", "statuses"),
    Route(
        Operations.STATUSES_UPDATE,
        "PATCH",
        "/projects/{project_id}/statuses/{status_id}",
        "statuses",
    ),
    Route(
        Operations.STATUSES_DELETE,
        "DELETE",
        "/projects/{project_id}/statuses/{status_id}",
        "statuses",
    ),
    Route(Operations.TASKS_RESTORE, "POST", "/tasks/{task_id}/restore", "tasks"),
    Route(Operations.TASKS_BULK, "POST", "/projects/{project_id}/tasks/bulk", "tasks"),
    Route(Operations.TASKS_DUPLICATE, "POST", "/tasks/{task_id}/duplicate", "tasks"),
    Route(Operations.TASKS_ACTIVITY_LIST, "GET", "/tasks/{task_id}/activity", "tasks"),
    Route(Operations.TASKS_ATTACHMENTS_LIST, "GET", "/tasks/{task_id}/attachments", "tasks"),
    Route(Operations.TASKS_GET_BY_KEY, "GET", "/projects/{project_id}/tasks/key/{key}", "tasks"),
    Route(Operations.TASKS_TAGS_ADD, "PUT", "/tasks/{task_id}/tags/{tag_id}", "tasks"),
    Route(Operations.TASKS_TAGS_REMOVE, "DELETE", "/tasks/{task_id}/tags/{tag_id}", "tasks"),
    Route(Operations.TASKS_WATCHERS_ADD, "PUT", "/tasks/{task_id}/watchers/{user_id}", "tasks"),
    Route(
        Operations.TASKS_WATCHERS_REMOVE,
        "DELETE",
        "/tasks/{task_id}/watchers/{user_id}",
        "tasks",
    ),
    Route(Operations.TASKS_RELATIONS_CREATE, "POST", "/tasks/{task_id}/relations", "tasks"),
    Route(
        Operations.TASKS_RELATIONS_DELETE,
        "DELETE",
        "/tasks/{task_id}/relations/{relation_id}",
        "tasks",
    ),
    Route(Operations.ATTACHMENTS_DELETE, "DELETE", "/attachments/{attachment_id}", "tasks"),
    Route(Operations.TAGS_LIST, "GET", "/workspaces/{workspace_id}/tags", "tags"),
    Route(Operations.COMMENTS_UPDATE, "PATCH", "/comments/{comment_id}", "comments"),
    Route(Operations.COMMENTS_DELETE, "DELETE", "/comments/{comment_id}", "comments"),
    Route(
        Operations.COMMENTS_REACTIONS_ADD,
        "POST",
        "/comments/{comment_id}/reactions",
        "comments",
    ),
    Route(
        Operations.COMMENTS_REACTIONS_REMOVE,
        "DELETE",
        "/comments/{comment_id}/reactions/{emoji}",
        "comments",
    ),
    Route(Operations.COMMENTS_RESOLVE, "POST", "/comments/{comment_id}/resolve", "comments"),
    Route(Operations.COMMENTS_UNRESOLVE, "POST", "/comments/{comment_id}/unresolve", "comments"),
    Route(Operations.SEARCH, "GET", "/search", "search"),
    Route(Operations.INBOX_LIST, "GET", "/inbox", "inbox"),
    Route(Operations.INBOX_READ, "POST", "/inbox/read", "inbox"),
    Route(Operations.INBOX_READ_ALL, "POST", "/inbox/read-all", "inbox"),
    # Project overview and status updates (EAB-98).
    Route(
        Operations.PROJECTS_OVERVIEW_GET,
        "GET",
        "/projects/{project_id}/overview",
        "projects",
    ),
    Route(
        Operations.PROJECTS_OVERVIEW_UPDATE,
        "PATCH",
        "/projects/{project_id}/overview",
        "projects",
    ),
    Route(
        Operations.PROJECTS_OVERVIEW_RESOURCES_REORDER,
        "PUT",
        "/projects/{project_id}/overview/resources/order",
        "projects",
    ),
    Route(
        Operations.PROJECTS_OVERVIEW_RESOURCES_ADD,
        "POST",
        "/projects/{project_id}/overview/resources",
        "projects",
    ),
    Route(
        Operations.PROJECTS_OVERVIEW_RESOURCES_UPDATE,
        "PATCH",
        "/projects/{project_id}/overview/resources/{resource_id}",
        "projects",
    ),
    Route(
        Operations.PROJECTS_OVERVIEW_RESOURCES_DELETE,
        "DELETE",
        "/projects/{project_id}/overview/resources/{resource_id}",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_LIST,
        "GET",
        "/projects/{project_id}/status-updates",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_CREATE,
        "POST",
        "/projects/{project_id}/status-updates",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_GET,
        "GET",
        "/projects/{project_id}/status-updates/{update_id}",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_UPDATE,
        "PATCH",
        "/projects/{project_id}/status-updates/{update_id}",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_DELETE,
        "DELETE",
        "/projects/{project_id}/status-updates/{update_id}",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_COMMENTS_LIST,
        "GET",
        "/projects/{project_id}/status-updates/{update_id}/comments",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_COMMENTS_CREATE,
        "POST",
        "/projects/{project_id}/status-updates/{update_id}/comments",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_COMMENTS_UPDATE,
        "PATCH",
        "/projects/{project_id}/status-updates/{update_id}/comments/{comment_id}",
        "projects",
    ),
    Route(
        Operations.PROJECTS_STATUS_UPDATES_COMMENTS_DELETE,
        "DELETE",
        "/projects/{project_id}/status-updates/{update_id}/comments/{comment_id}",
        "projects",
    ),
)


def _extension_operations() -> tuple[Operation, ...]:
    """The MCP-only routes as dispatch-client operations."""
    return tuple(
        Operation(
            id=declared.operation_id,
            method=declared.method,
            path=declared.path,
            resource=declared.resource,
            required_scope=Scope.READ if _safe_method(declared.method) else Scope.WRITE,
            request_model=None,
            # GET routes keep any JSON shape; write routes keep the raw
            # object (or an empty body) so the MCP envelopes stay exact.
            response_model=AnyJson if declared.method == "GET" else None,
            path_params=path_placeholders(declared.path),
            summary=f"dispatch-mcp route {declared.operation_id}",
        )
        for declared in _EXTENSION_ROUTES
    )


def build_registry() -> OperationRegistry:
    """Build the MCP registry: the client default table plus MCP-only routes."""
    registry = default_registry().extend(_extension_operations())
    registry.validate()
    return registry


# One registry snapshot derives the route table; build_registry() returns a
# fresh copy per client so ad-hoc compatibility routes never leak between them.
_ROUTES_REGISTRY: OperationRegistry = build_registry()
ROUTES: tuple[Route, ...] = tuple(
    Route(
        operation_id=operation.id,
        method=operation.method,
        path=operation.path,
        resource=operation.resource,
    )
    for operation in _ROUTES_REGISTRY
)
