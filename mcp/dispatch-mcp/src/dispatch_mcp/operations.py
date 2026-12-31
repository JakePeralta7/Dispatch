"""The MCP's Dispatch operation table and route resolution.

Every Dispatch route the tool helpers call is resolved here. Routes that
already exist in ``dispatch-client``'s default table keep that table's
operation id; MCP-only routes use the ``mcp.<resource>.<action>`` namespace and
are appended with :meth:`dispatch_client.OperationRegistry.extend` (never by
forking the package). :class:`Operations` names the ids so helpers do not spell
strings inline.

The route table is derived from one data table: the default client operation
ids plus the MCP-only route definitions, so there is exactly one source of
method, path and resource metadata.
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


@dataclass(frozen=True, slots=True)
class _OpDef:
    """One operation definition (single source for IDs and MCP-owned routes)."""

    name: str
    operation_id: str
    method: str = ""
    path: str = ""
    resource: str = ""

    @property
    def extension(self) -> bool:
        """True when this is an MCP-only route (not in dispatch-client default table)."""
        return bool(self.method)


# Single source of truth for operation IDs and MCP-owned route definitions.
# Entries with method/path/resource are MCP-only extension routes registered
# via OperationRegistry.extend(). Entries without them are dispatch-client
# default-table operations (route metadata owned by dispatch-client).
_OP_DEFS: tuple[_OpDef, ...] = (
    # dispatch-client default table
    _OpDef("AUTH_ME", "auth.me"),
    _OpDef("COMMENTS_CREATE", "comments.create"),
    _OpDef("COMMENTS_LIST", "comments.list"),
    _OpDef("PROJECTS_GET", "projects.get"),
    _OpDef("STATUSES_LIST", "statuses.list"),
    _OpDef("TASKS_ASSIGNEES_ADD", "tasks.assignees.add"),
    _OpDef("TASKS_ASSIGNEES_REMOVE", "tasks.assignees.remove"),
    _OpDef("TASKS_ASSIGNEES_SET_PRIMARY", "tasks.assignees.set_primary"),
    _OpDef("TASKS_CREATE", "tasks.create"),
    _OpDef("TASKS_DELETE", "tasks.delete"),
    _OpDef("TASKS_GET", "tasks.get"),
    _OpDef("TASKS_LIST", "tasks.list"),
    _OpDef("TASKS_MOVE", "tasks.move"),
    _OpDef("TASKS_UPDATE", "tasks.update"),
    _OpDef("INBOX_UNREAD_COUNT", "inbox.unread_count"),
    _OpDef("NOTIFICATION_MUTES_CREATE", "notifications.create_mute"),
    _OpDef("NOTIFICATION_MUTES_DELETE", "notifications.delete_mute"),
    _OpDef("NOTIFICATION_MUTES_LIST", "notifications.list_mutes"),
    _OpDef("NOTIFICATION_PREFERENCES_GET", "notifications.get_preferences"),
    _OpDef("NOTIFICATION_PREFERENCES_UPDATE", "notifications.update_preferences"),
    _OpDef("PROJECT_TEMPLATES_CREATE", "project_templates.create"),
    _OpDef("PROJECT_TEMPLATES_DELETE", "project_templates.delete"),
    _OpDef("PROJECT_TEMPLATES_GET", "project_templates.get"),
    _OpDef("PROJECT_TEMPLATES_INSTANTIATE", "project_templates.instantiate"),
    _OpDef("PROJECT_TEMPLATES_LIST", "project_templates.list"),
    _OpDef("PROJECT_TEMPLATES_UPDATE", "project_templates.update"),
    _OpDef("TASKS_RECURRENCE_DELETE", "tasks.delete_recurrence"),
    _OpDef("TASKS_RECURRENCE_GET", "tasks.get_recurrence"),
    _OpDef("TASKS_RECURRENCE_SET", "tasks.set_recurrence"),
    _OpDef("TASK_TEMPLATES_CREATE", "task_templates.create"),
    _OpDef("TASK_TEMPLATES_DELETE", "task_templates.delete"),
    _OpDef("TASK_TEMPLATES_GET", "task_templates.get"),
    _OpDef("TASK_TEMPLATES_INSTANTIATE", "task_templates.instantiate"),
    _OpDef("TASK_TEMPLATES_LIST", "task_templates.list"),
    _OpDef("TASK_TEMPLATES_UPDATE", "task_templates.update"),
    # MCP-only routes (registered by OperationRegistry.extend)
    _OpDef("WORKSPACES_LIST", "mcp.workspaces.list", "GET", "/workspaces", "workspaces"),
    _OpDef("WORKSPACES_CREATE", "mcp.workspaces.create", "POST", "/workspaces", "workspaces"),
    _OpDef(
        "WORKSPACES_GET", "mcp.workspaces.get", "GET", "/workspaces/{workspace_id}", "workspaces"
    ),
    _OpDef(
        "WORKSPACES_UPDATE",
        "mcp.workspaces.update",
        "PATCH",
        "/workspaces/{workspace_id}",
        "workspaces",
    ),
    _OpDef(
        "WORKSPACES_DELETE",
        "mcp.workspaces.delete",
        "DELETE",
        "/workspaces/{workspace_id}",
        "workspaces",
    ),
    _OpDef(
        "WORKSPACES_MEMBERS_LIST",
        "mcp.workspaces.members.list",
        "GET",
        "/workspaces/{workspace_id}/members",
        "workspaces",
    ),
    _OpDef(
        "WORKSPACES_MEMBERS_ADD",
        "mcp.workspaces.members.add",
        "POST",
        "/workspaces/{workspace_id}/members",
        "workspaces",
    ),
    _OpDef(
        "WORKSPACES_MEMBERS_UPDATE",
        "mcp.workspaces.members.update",
        "PATCH",
        "/workspaces/{workspace_id}/members/{user_id}",
        "workspaces",
    ),
    _OpDef(
        "WORKSPACES_MEMBERS_REMOVE",
        "mcp.workspaces.members.remove",
        "DELETE",
        "/workspaces/{workspace_id}/members/{user_id}",
        "workspaces",
    ),
    _OpDef(
        "WORKSPACES_CUSTOM_FIELDS_LIST",
        "mcp.workspaces.custom_fields.list",
        "GET",
        "/workspaces/{workspace_id}/custom-fields",
        "custom_fields",
    ),
    _OpDef(
        "WORKSPACES_CUSTOM_FIELDS_CREATE",
        "mcp.workspaces.custom_fields.create",
        "POST",
        "/workspaces/{workspace_id}/custom-fields",
        "custom_fields",
    ),
    _OpDef(
        "WORKSPACES_CUSTOM_FIELDS_GET",
        "mcp.workspaces.custom_fields.get",
        "GET",
        "/workspaces/{workspace_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    _OpDef(
        "WORKSPACES_CUSTOM_FIELDS_UPDATE",
        "mcp.workspaces.custom_fields.update",
        "PATCH",
        "/workspaces/{workspace_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    _OpDef(
        "WORKSPACES_CUSTOM_FIELDS_DELETE",
        "mcp.workspaces.custom_fields.delete",
        "DELETE",
        "/workspaces/{workspace_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    _OpDef("PROJECTS_LIST", "mcp.projects.list", "GET", "/projects", "projects"),
    _OpDef("PROJECTS_UPDATE", "mcp.projects.update", "PATCH", "/projects/{project_id}", "projects"),
    _OpDef(
        "PROJECTS_DELETE", "mcp.projects.delete", "DELETE", "/projects/{project_id}", "projects"
    ),
    _OpDef(
        "PROJECTS_LIST_WORKSPACE",
        "mcp.projects.list_workspace",
        "GET",
        "/workspaces/{workspace_id}/projects",
        "projects",
    ),
    _OpDef(
        "PROJECTS_CREATE",
        "mcp.projects.create",
        "POST",
        "/workspaces/{workspace_id}/projects",
        "projects",
    ),
    # A large import can outlive the default 30s DISPATCH_TIMEOUT. The
    # operation is deliberately not retry_safe (the backend has no
    # idempotency key), so a timeout never replays it automatically; raise
    # DISPATCH_TIMEOUT for big archives and check the workspace before a
    # manual retry (README).
    _OpDef("PROJECTS_IMPORT", "mcp.projects.import", "POST", "/projects/import", "projects"),
    _OpDef(
        "PROJECTS_MEMBERS_LIST",
        "mcp.projects.members.list",
        "GET",
        "/projects/{project_id}/members",
        "projects",
    ),
    _OpDef(
        "PROJECTS_MEMBERS_ADD",
        "mcp.projects.members.add",
        "POST",
        "/projects/{project_id}/members",
        "projects",
    ),
    _OpDef(
        "PROJECTS_MEMBERS_UPDATE",
        "mcp.projects.members.update",
        "PATCH",
        "/projects/{project_id}/members/{user_id}",
        "projects",
    ),
    _OpDef(
        "PROJECTS_MEMBERS_REMOVE",
        "mcp.projects.members.remove",
        "DELETE",
        "/projects/{project_id}/members/{user_id}",
        "projects",
    ),
    _OpDef(
        "PROJECTS_CUSTOM_FIELDS_LIST",
        "mcp.projects.custom_fields.list",
        "GET",
        "/projects/{project_id}/custom-fields",
        "custom_fields",
    ),
    _OpDef(
        "PROJECTS_CUSTOM_FIELDS_ENABLE",
        "mcp.projects.custom_fields.enable",
        "POST",
        "/projects/{project_id}/custom-fields",
        "custom_fields",
    ),
    _OpDef(
        "PROJECTS_CUSTOM_FIELDS_UPDATE",
        "mcp.projects.custom_fields.update",
        "PATCH",
        "/projects/{project_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    _OpDef(
        "PROJECTS_CUSTOM_FIELDS_DISABLE",
        "mcp.projects.custom_fields.disable",
        "DELETE",
        "/projects/{project_id}/custom-fields/{field_id}",
        "custom_fields",
    ),
    _OpDef(
        "PROJECTS_ARCHIVE",
        "mcp.projects.archive",
        "POST",
        "/projects/{project_id}/archive",
        "projects",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_LIST",
        "mcp.projects.webhooks.list",
        "GET",
        "/projects/{project_id}/webhooks",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_CREATE",
        "mcp.projects.webhooks.create",
        "POST",
        "/projects/{project_id}/webhooks",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_GET",
        "mcp.projects.webhooks.get",
        "GET",
        "/projects/{project_id}/webhooks/{webhook_id}",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_UPDATE",
        "mcp.projects.webhooks.update",
        "PATCH",
        "/projects/{project_id}/webhooks/{webhook_id}",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_DELETE",
        "mcp.projects.webhooks.delete",
        "DELETE",
        "/projects/{project_id}/webhooks/{webhook_id}",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_ROTATE_SECRET",
        "mcp.projects.webhooks.rotate_secret",
        "POST",
        "/projects/{project_id}/webhooks/{webhook_id}/rotate-secret",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_TEST",
        "mcp.projects.webhooks.test",
        "POST",
        "/projects/{project_id}/webhooks/{webhook_id}/test",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_DELIVERIES_LIST",
        "mcp.projects.webhooks.deliveries.list",
        "GET",
        "/projects/{project_id}/webhooks/{webhook_id}/deliveries",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_DELIVERIES_GET",
        "mcp.projects.webhooks.deliveries.get",
        "GET",
        "/projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_WEBHOOKS_DELIVERIES_REPLAY",
        "mcp.projects.webhooks.deliveries.replay",
        "POST",
        "/projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/replay",
        "webhooks",
    ),
    _OpDef(
        "PROJECTS_ACTIVITY_LIST",
        "mcp.projects.activity.list",
        "GET",
        "/projects/{project_id}/activity",
        "projects",
    ),
    _OpDef(
        "EXPORT_PROJECT", "mcp.export.project", "GET", "/projects/{project_id}/export", "export"
    ),
    _OpDef(
        "PROJECTS_BOARDS_LIST",
        "mcp.projects.boards.list",
        "GET",
        "/projects/{project_id}/boards",
        "boards",
    ),
    _OpDef(
        "PROJECTS_BOARDS_CREATE",
        "mcp.projects.boards.create",
        "POST",
        "/projects/{project_id}/boards",
        "boards",
    ),
    _OpDef(
        "PROJECTS_BOARDS_UPDATE",
        "mcp.projects.boards.update",
        "PATCH",
        "/projects/{project_id}/boards/{board_id}",
        "boards",
    ),
    _OpDef(
        "PROJECTS_BOARDS_DELETE",
        "mcp.projects.boards.delete",
        "DELETE",
        "/projects/{project_id}/boards/{board_id}",
        "boards",
    ),
    _OpDef(
        "STATUSES_CREATE",
        "mcp.statuses.create",
        "POST",
        "/projects/{project_id}/statuses",
        "statuses",
    ),
    _OpDef(
        "STATUSES_UPDATE",
        "mcp.statuses.update",
        "PATCH",
        "/projects/{project_id}/statuses/{status_id}",
        "statuses",
    ),
    _OpDef(
        "STATUSES_DELETE",
        "mcp.statuses.delete",
        "DELETE",
        "/projects/{project_id}/statuses/{status_id}",
        "statuses",
    ),
    _OpDef("TASKS_RESTORE", "mcp.tasks.restore", "POST", "/tasks/{task_id}/restore", "tasks"),
    _OpDef("TASKS_BULK", "mcp.tasks.bulk", "POST", "/projects/{project_id}/tasks/bulk", "tasks"),
    _OpDef("TASKS_DUPLICATE", "mcp.tasks.duplicate", "POST", "/tasks/{task_id}/duplicate", "tasks"),
    _OpDef(
        "TASKS_ACTIVITY_LIST",
        "mcp.tasks.activity.list",
        "GET",
        "/tasks/{task_id}/activity",
        "tasks",
    ),
    _OpDef(
        "TASKS_ATTACHMENTS_LIST",
        "mcp.tasks.attachments.list",
        "GET",
        "/tasks/{task_id}/attachments",
        "tasks",
    ),
    _OpDef(
        "TASKS_GET_BY_KEY",
        "mcp.tasks.get_by_key",
        "GET",
        "/projects/{project_id}/tasks/key/{key}",
        "tasks",
    ),
    _OpDef(
        "TASKS_TAGS_ADD", "mcp.tasks.tags.add", "PUT", "/tasks/{task_id}/tags/{tag_id}", "tasks"
    ),
    _OpDef(
        "TASKS_TAGS_REMOVE",
        "mcp.tasks.tags.remove",
        "DELETE",
        "/tasks/{task_id}/tags/{tag_id}",
        "tasks",
    ),
    _OpDef(
        "TASKS_WATCHERS_ADD",
        "mcp.tasks.watchers.add",
        "PUT",
        "/tasks/{task_id}/watchers/{user_id}",
        "tasks",
    ),
    _OpDef(
        "TASKS_WATCHERS_REMOVE",
        "mcp.tasks.watchers.remove",
        "DELETE",
        "/tasks/{task_id}/watchers/{user_id}",
        "tasks",
    ),
    _OpDef(
        "TASKS_RELATIONS_CREATE",
        "mcp.tasks.relations.create",
        "POST",
        "/tasks/{task_id}/relations",
        "tasks",
    ),
    _OpDef(
        "TASKS_RELATIONS_DELETE",
        "mcp.tasks.relations.delete",
        "DELETE",
        "/tasks/{task_id}/relations/{relation_id}",
        "tasks",
    ),
    _OpDef(
        "ATTACHMENTS_DELETE",
        "mcp.attachments.delete",
        "DELETE",
        "/attachments/{attachment_id}",
        "tasks",
    ),
    _OpDef("TAGS_LIST", "mcp.tags.list", "GET", "/workspaces/{workspace_id}/tags", "tags"),
    _OpDef("COMMENTS_UPDATE", "mcp.comments.update", "PATCH", "/comments/{comment_id}", "comments"),
    _OpDef(
        "COMMENTS_DELETE", "mcp.comments.delete", "DELETE", "/comments/{comment_id}", "comments"
    ),
    _OpDef(
        "COMMENTS_REACTIONS_ADD",
        "mcp.comments.reactions.add",
        "POST",
        "/comments/{comment_id}/reactions",
        "comments",
    ),
    _OpDef(
        "COMMENTS_REACTIONS_REMOVE",
        "mcp.comments.reactions.remove",
        "DELETE",
        "/comments/{comment_id}/reactions/{emoji}",
        "comments",
    ),
    _OpDef(
        "COMMENTS_RESOLVE",
        "mcp.comments.resolve",
        "POST",
        "/comments/{comment_id}/resolve",
        "comments",
    ),
    _OpDef(
        "COMMENTS_UNRESOLVE",
        "mcp.comments.unresolve",
        "POST",
        "/comments/{comment_id}/unresolve",
        "comments",
    ),
    _OpDef("SEARCH", "mcp.search", "GET", "/search", "search"),
    _OpDef("INBOX_LIST", "mcp.inbox.list", "GET", "/inbox", "inbox"),
    _OpDef("INBOX_READ", "mcp.inbox.read", "POST", "/inbox/read", "inbox"),
    _OpDef("INBOX_READ_ALL", "mcp.inbox.read_all", "POST", "/inbox/read-all", "inbox"),
)


class _OperationsMeta(type):
    def __getattr__(cls, name: str) -> str:
        msg = f"type object {cls.__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)


class Operations(metaclass=_OperationsMeta):
    """Operation ids used by the MCP helpers (the ``Operations.X`` constants)."""


for _op_def in _OP_DEFS:
    setattr(Operations, _op_def.name, _op_def.operation_id)
del _op_def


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


_EXTENSION_ROUTES: tuple[Route, ...] = tuple(
    Route(op.operation_id, op.method, op.path, op.resource) for op in _OP_DEFS if op.extension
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
