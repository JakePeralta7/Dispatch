"""Typed resource methods over registered operation ids.

Every method is a thin wrapper around ``executor.execute(operation_id, ...)``:
resources never build URLs and never touch the transport. Each class declares
``operation_ids`` for the ids its methods use; a test keeps that declaration in
sync with the code and the registry, and the OpenAPI coverage report uses it to
list registry operations that are only reachable through ``execute()``.
"""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult
from .auth import AuthResource
from .automations import AutomationsResource
from .dashboards import DashboardsResource
from .forms import FormsResource
from .goals import GoalsResource, PortfoliosResource
from .notifications import NotificationsResource
from .projects import ProjectsResource
from .saved_filters import SavedFiltersResource
from .sharing import GuestsResource, ShareLinksResource
from .statuses import StatusesResource
from .tasks import TasksResource
from .templates import TemplatesResource
from .time_tracking import TimeTrackingResource
from .workload import WorkloadResource

__all__ = [
    "AuthResource",
    "AutomationsResource",
    "FormsResource",
    "GuestsResource",
    "NotificationsResource",
    "ShareLinksResource",
    "DashboardsResource",
    "ProjectsResource",
    "Resources",
    "GoalsResource",
    "PortfoliosResource",
    "SavedFiltersResource",
    "StatusesResource",
    "TasksResource",
    "TemplatesResource",
    "TimeTrackingResource",
    "WorkloadResource",
    "typed_operation_ids",
]


class Resources:
    """The resource namespaces exposed by :class:`DispatchClient`."""

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self.auth = AuthResource(execute)
        self.automations = AutomationsResource(execute)
        self.forms = FormsResource(execute)
        self.share_links = ShareLinksResource(execute)
        self.guests = GuestsResource(execute)
        self.notifications = NotificationsResource(execute)
        self.dashboards = DashboardsResource(execute)
        self.goals = GoalsResource(execute)
        self.portfolios = PortfoliosResource(execute)
        self.projects = ProjectsResource(execute)
        self.saved_filters = SavedFiltersResource(execute)
        self.statuses = StatusesResource(execute)
        self.tasks = TasksResource(execute)
        self.templates = TemplatesResource(execute)
        self.time_tracking = TimeTrackingResource(execute)
        self.workload = WorkloadResource(execute)


def typed_operation_ids() -> frozenset[str]:
    """Every operation id referenced by a typed resource method."""
    classes = (
        AuthResource,
        AutomationsResource,
        FormsResource,
        GuestsResource,
        NotificationsResource,
        ShareLinksResource,
        DashboardsResource,
        GoalsResource,
        PortfoliosResource,
        ProjectsResource,
        SavedFiltersResource,
        StatusesResource,
        TasksResource,
        TemplatesResource,
        TimeTrackingResource,
        WorkloadResource,
    )
    return frozenset(
        operation_id for resource in classes for operation_id in resource.operation_ids
    )
