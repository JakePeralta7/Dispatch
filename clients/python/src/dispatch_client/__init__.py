"""Python client for the Dispatch task-board REST API (/api/v1)."""

from ._version import __version__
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
from .pagination import Page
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
    "AsyncTransport",
    "AuthenticationError",
    "ConfigurationError",
    "DispatchClientError",
    "HttpxAsyncTransport",
    "HttpxSyncTransport",
    "IdempotencyInProgressError",
    "NotFoundError",
    "Page",
    "PermissionDeniedError",
    "PluginError",
    "PreparedRequest",
    "ProtocolError",
    "RateLimitedError",
    "RawResponse",
    "RetryDecision",
    "RetryPolicy",
    "ServerError",
    "SyncTransport",
    "Timeout",
    "TransportError",
    "ValidationFailedError",
    "VersionConflictError",
    "__version__",
    "normalize_base_url",
]
