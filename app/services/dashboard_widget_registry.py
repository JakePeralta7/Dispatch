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
from types import MappingProxyType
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


def _freeze_value(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze_value(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    return value


def _freeze_config(config: Mapping[str, object]) -> Mapping[str, object]:
    return MappingProxyType({str(key): _freeze_value(value) for key, value in config.items()})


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

    def __post_init__(self) -> None:
        # The spec is frozen, but a plain dict would remain mutable through the
        # Mapping reference; copy and freeze it so callers cannot mutate defaults.
        object.__setattr__(self, "default_config", _freeze_config(self.default_config))


WIDGET_SPECS: dict[str, DashboardWidgetSpec] = {}
_FROZEN = False


def _set_frozen(value: bool) -> None:
    global _FROZEN
    _FROZEN = value


def _ensure_mutable() -> None:
    if _FROZEN:
        raise RuntimeError("dashboard widget registry is frozen; thaw it for test registration")


def freeze_widget_registry() -> None:
    """Freeze the registry after startup/built-in registration."""
    _set_frozen(True)


def thaw_widget_registry() -> None:
    """Thaw the registry for explicit test registration."""
    _set_frozen(False)


@contextmanager
def _temporary_thaw() -> Iterator[None]:
    was_frozen = _FROZEN
    _set_frozen(False)
    try:
        yield
    finally:
        _set_frozen(was_frozen)


def register_widget_spec(spec: DashboardWidgetSpec) -> DashboardWidgetSpec:
    _ensure_mutable()
    if spec.kind in WIDGET_SPECS:
        raise ValueError(f"duplicate dashboard widget spec: {spec.kind!r}")
    WIDGET_SPECS[spec.kind] = spec
    return spec


def unregister_widget_spec(kind: str) -> None:
    _ensure_mutable()
    WIDGET_SPECS.pop(kind, None)


@contextmanager
def temporary_widget_spec(spec: DashboardWidgetSpec) -> Iterator[DashboardWidgetSpec]:
    """Register a test/extension widget and remove it on exit."""
    with _temporary_thaw():
        register_widget_spec(spec)
        try:
            yield spec
        finally:
            unregister_widget_spec(spec.kind)
