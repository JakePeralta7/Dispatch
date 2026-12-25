"""Structured first-party registry for dashboard widget kinds.

Each immutable :class:`DashboardWidgetSpec` owns the kind's display label,
config fields, default config, config validator, live-row reference validator,
compute handler, default title and CSV renderer. ``app.services.dashboards``
registers the built-ins and resolves them by kind instead of keeping parallel
``if/elif`` chains. Registrations reject duplicates; tests can register a
throwaway widget through :func:`temporary_widget_spec`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.schemas.dashboards import DashboardFilters, WidgetDataRead

if TYPE_CHECKING:
    from sqlalchemy import Select
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models import Dashboard, DashboardWidget, User


@dataclass(slots=True)
class WidgetReferenceValidationContext:
    db: AsyncSession
    user: User
    workspace_id: int
    config: dict[str, object]


@dataclass(slots=True)
class WidgetComputeContext:
    db: AsyncSession
    user: User
    dashboard: Dashboard
    widget: DashboardWidget
    config: dict[str, object]
    scope: Select[int]
    filters: DashboardFilters
    result: WidgetDataRead


WidgetConfigValidator = Callable[[dict[str, object] | None], dict[str, object]]
WidgetReferenceValidator = Callable[[WidgetReferenceValidationContext], Awaitable[None]]
WidgetComputeHandler = Callable[[WidgetComputeContext], Awaitable[None]]
WidgetTitleHandler = Callable[[dict[str, object]], str]
WidgetCsvRenderer = Callable[[WidgetDataRead], str]


@dataclass(frozen=True, slots=True)
class DashboardWidgetSpec:
    kind: str
    label: str
    config_fields: tuple[str, ...]
    default_config: Mapping[str, object]
    validate: WidgetConfigValidator
    compute: WidgetComputeHandler
    default_title: WidgetTitleHandler
    render_csv: WidgetCsvRenderer
    validate_references: WidgetReferenceValidator | None = None


WIDGET_SPECS: dict[str, DashboardWidgetSpec] = {}


def register_widget_spec(spec: DashboardWidgetSpec) -> DashboardWidgetSpec:
    if spec.kind in WIDGET_SPECS:
        raise ValueError(f"duplicate dashboard widget spec: {spec.kind!r}")
    WIDGET_SPECS[spec.kind] = spec
    return spec


def unregister_widget_spec(kind: str) -> None:
    WIDGET_SPECS.pop(kind, None)


@contextmanager
def temporary_widget_spec(spec: DashboardWidgetSpec) -> Iterator[DashboardWidgetSpec]:
    """Register a test/extension widget and remove it on exit."""
    register_widget_spec(spec)
    try:
        yield spec
    finally:
        unregister_widget_spec(spec.kind)
