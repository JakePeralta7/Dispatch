"""Python client for the Dispatch task-board REST API (/api/v1)."""

from ._version import __version__
from .client import AsyncDispatchClient, DispatchClient
from .errors import (
    AuthenticationError,
    ConfigurationError,
    DispatchClientError,
    IdempotencyInProgressError,
    NotFoundError,
    PermissionDeniedError,
    PluginError,
    ProtocolError,
    RateLimitedError,
    ServerError,
    TransportError,
    ValidationFailedError,
    VersionConflictError,
)
from .executor import OperationResult
from .operations import OPERATIONS, default_registry
from .pagination import Page
from .plugins.base import Plugin, PluginChain, PluginIssue, PluginSlot
from .plugins.builtin import (
    AuthPlugin,
    CorrelationPlugin,
    IdempotencyPlugin,
    RedactionPlugin,
    RequestMetric,
    TelemetryPlugin,
    UrlGuardPlugin,
)
from .registry import (
    IdempotencySupport,
    Operation,
    OperationRegistry,
    ReplaySemantics,
    Scope,
)
from .resources import (
    AuthResource,
    ProjectsResource,
    Resources,
    StatusesResource,
    TasksResource,
)
from .retry import RetryDecision, RetryPolicy
from .transport import (
    MAX_TIMEOUT_SECONDS,
    AsyncTransport,
    HttpxAsyncTransport,
    HttpxSyncTransport,
    PreparedRequest,
    RawResponse,
    SyncTransport,
    Timeout,
    normalize_base_url,
)

__all__ = [
    "MAX_TIMEOUT_SECONDS",
    "OPERATIONS",
    "AsyncDispatchClient",
    "AsyncTransport",
    "AuthenticationError",
    "AuthPlugin",
    "AuthResource",
    "ConfigurationError",
    "CorrelationPlugin",
    "DispatchClient",
    "DispatchClientError",
    "HttpxAsyncTransport",
    "HttpxSyncTransport",
    "IdempotencyInProgressError",
    "IdempotencyPlugin",
    "IdempotencySupport",
    "NotFoundError",
    "Operation",
    "OperationRegistry",
    "OperationResult",
    "Page",
    "PermissionDeniedError",
    "Plugin",
    "PluginChain",
    "PluginError",
    "PluginIssue",
    "PluginSlot",
    "PreparedRequest",
    "ProjectsResource",
    "ProtocolError",
    "RateLimitedError",
    "RawResponse",
    "RedactionPlugin",
    "ReplaySemantics",
    "RequestMetric",
    "Resources",
    "RetryDecision",
    "RetryPolicy",
    "Scope",
    "ServerError",
    "StatusesResource",
    "SyncTransport",
    "TasksResource",
    "TelemetryPlugin",
    "Timeout",
    "TransportError",
    "UrlGuardPlugin",
    "ValidationFailedError",
    "VersionConflictError",
    "__version__",
    "default_registry",
    "normalize_base_url",
]
