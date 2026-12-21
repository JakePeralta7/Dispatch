"""Public client facades: synchronous and asynchronous.

Both facades share the same core: the registry, the plugin chain, the retry
policy and the result/error mapping. Only the transport call and the executor
(``send`` vs ``await send``) differ, which the parity test keeps honest.

The token is held as a :class:`~pydantic.SecretStr`; the only public token
state is :attr:`DispatchClient.token_configured`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from types import TracebackType

from pydantic import SecretStr

from .errors import ConfigurationError
from .executor import AsyncExecutor, OperationResult, SyncExecutor
from .operations import default_registry
from .plugins.base import BodyValue, Plugin, PluginChain, QueryValue
from .plugins.builtin import (
    AuthPlugin,
    CorrelationPlugin,
    IdempotencyPlugin,
    RedactionPlugin,
    UrlGuardPlugin,
)
from .registry import OperationRegistry
from .resources import (
    AuthResource,
    AutomationsResource,
    DashboardsResource,
    FormsResource,
    GoalsResource,
    NotificationsResource,
    PortfoliosResource,
    ProjectsResource,
    Resources,
    SavedFiltersResource,
    StatusesResource,
    TasksResource,
    TemplatesResource,
    TimeTrackingResource,
    WorkloadResource,
)
from .retry import RetryPolicy
from .transport import (
    AsyncTransport,
    HttpxAsyncTransport,
    HttpxSyncTransport,
    SyncTransport,
    Timeout,
    normalize_base_url,
)

__all__ = ["AsyncDispatchClient", "DispatchClient"]


def _require_token(token: SecretStr) -> SecretStr:
    if not isinstance(token, SecretStr):
        raise ConfigurationError("the bearer token must be a pydantic SecretStr")
    return token


def _build_chain(
    base_url: str,
    token: SecretStr,
    plugins: Sequence[Plugin],
    *,
    allow_private_network: bool,
    resolver: Callable[[str], Iterable[str]] | None,
) -> PluginChain:
    """Merge caller plugins with the built-in defaults and validate the chain.

    Protected defaults (URL guard, bearer auth) can never be replaced: passing
    a plugin with the same id is a configuration error. Non-protected defaults
    (correlation, idempotency, redaction) are replaced by a caller plugin with
    the same id, e.g. to pass a configured ``traceparent``.
    """
    defaults: tuple[Plugin, ...] = (
        UrlGuardPlugin(
            base_url,
            allow_private_network=allow_private_network,
            resolver=resolver,
        ),
        AuthPlugin(token),
        CorrelationPlugin(),
        IdempotencyPlugin(),
        # The bearer token is a configured secret so it is scrubbed from error
        # details even when it appears outside an Authorization header.
        RedactionPlugin(secrets=[token]),
    )
    provided = tuple(plugins)
    provided_ids = {plugin.id for plugin in provided}
    merged = (
        *(plugin for plugin in defaults if plugin.protected or plugin.id not in provided_ids),
        *provided,
    )
    return PluginChain.build(merged, required=frozenset({"auth", "url_guard"}))


class DispatchClient:
    """Synchronous Dispatch API client.

    ``allow_insecure_http`` is only for an explicit operator opt-in (plain
    http base URL); ``allow_private_network`` is only for local or intranet
    Dispatch instances.
    """

    def __init__(
        self,
        base_url: str,
        token: SecretStr,
        *,
        timeout: Timeout | None = None,
        retry: RetryPolicy | None = None,
        plugins: Sequence[Plugin] = (),
        registry: OperationRegistry | None = None,
        transport: SyncTransport | None = None,
        allow_private_network: bool = False,
        allow_insecure_http: bool = False,
        resolver: Callable[[str], Iterable[str]] | None = None,
    ) -> None:
        self._token = _require_token(token)
        self._base_url = normalize_base_url(base_url, allow_insecure_http=allow_insecure_http)
        self._registry = registry if registry is not None else default_registry()
        self._registry.validate()
        self._transport = transport if transport is not None else HttpxSyncTransport()
        chain = _build_chain(
            self._base_url,
            self._token,
            plugins,
            allow_private_network=allow_private_network,
            resolver=resolver,
        )
        self._executor = SyncExecutor(
            self._transport,
            registry=self._registry,
            base_url=self._base_url,
            chain=chain,
            retry=retry,
            timeout=timeout,
        )
        self._resources = Resources(self._executor.execute)

    @property
    def token_configured(self) -> bool:
        """Whether a non-empty bearer token is configured (never the token)."""
        return bool(self._token.get_secret_value())

    @property
    def base_url(self) -> str:
        """The normalized base URL (always ends in ``/api/v1``)."""
        return self._base_url

    @property
    def auth(self) -> AuthResource:
        return self._resources.auth

    @property
    def automations(self) -> AutomationsResource:
        return self._resources.automations

    @property
    def forms(self) -> FormsResource:
        return self._resources.forms

    @property
    def notifications(self) -> NotificationsResource:
        return self._resources.notifications

    def dashboards(self) -> DashboardsResource:
        return self._resources.dashboards

    @property
    def goals(self) -> GoalsResource:
        return self._resources.goals

    @property
    def portfolios(self) -> PortfoliosResource:
        return self._resources.portfolios

    @property
    def projects(self) -> ProjectsResource:
        return self._resources.projects

    @property
    def saved_filters(self) -> SavedFiltersResource:
        return self._resources.saved_filters

    @property
    def statuses(self) -> StatusesResource:
        return self._resources.statuses

    @property
    def tasks(self) -> TasksResource:
        return self._resources.tasks

    @property
    def templates(self) -> TemplatesResource:
        return self._resources.templates

    @property
    def time_tracking(self) -> TimeTrackingResource:
        return self._resources.time_tracking

    @property
    def workload(self) -> WorkloadResource:
        return self._resources.workload

    def execute(
        self,
        operation_id: str,
        *,
        path_params: Mapping[str, object] | None = None,
        query: Mapping[str, QueryValue] | None = None,
        body: BodyValue = None,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> OperationResult:
        """Run one registered operation."""
        return self._executor.execute(
            operation_id,
            path_params=path_params,
            query=query,
            body=body,
            idempotency_key=idempotency_key,
            request_id=request_id,
        )

    def close(self) -> None:
        """Close the underlying transport."""
        self._transport.close()

    def __enter__(self) -> DispatchClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


class AsyncDispatchClient:
    """Asynchronous Dispatch API client mirroring :class:`DispatchClient`.

    Typed resources are synchronous by nature; async consumers call
    :meth:`execute` with an operation id (or await a resource coroutine they
    build themselves).
    """

    def __init__(
        self,
        base_url: str,
        token: SecretStr,
        *,
        timeout: Timeout | None = None,
        retry: RetryPolicy | None = None,
        plugins: Sequence[Plugin] = (),
        registry: OperationRegistry | None = None,
        transport: AsyncTransport | None = None,
        allow_private_network: bool = False,
        allow_insecure_http: bool = False,
        resolver: Callable[[str], Iterable[str]] | None = None,
    ) -> None:
        self._token = _require_token(token)
        self._base_url = normalize_base_url(base_url, allow_insecure_http=allow_insecure_http)
        self._registry = registry if registry is not None else default_registry()
        self._registry.validate()
        self._transport = transport if transport is not None else HttpxAsyncTransport()
        chain = _build_chain(
            self._base_url,
            self._token,
            plugins,
            allow_private_network=allow_private_network,
            resolver=resolver,
        )
        self._executor = AsyncExecutor(
            self._transport,
            registry=self._registry,
            base_url=self._base_url,
            chain=chain,
            retry=retry,
            timeout=timeout,
        )

    @property
    def token_configured(self) -> bool:
        """Whether a non-empty bearer token is configured (never the token)."""
        return bool(self._token.get_secret_value())

    @property
    def base_url(self) -> str:
        """The normalized base URL (always ends in ``/api/v1``)."""
        return self._base_url

    async def execute(
        self,
        operation_id: str,
        *,
        path_params: Mapping[str, object] | None = None,
        query: Mapping[str, QueryValue] | None = None,
        body: BodyValue = None,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> OperationResult:
        """Run one registered operation."""
        return await self._executor.execute(
            operation_id,
            path_params=path_params,
            query=query,
            body=body,
            idempotency_key=idempotency_key,
            request_id=request_id,
        )

    async def aclose(self) -> None:
        """Close the underlying async transport."""
        await self._transport.aclose()

    async def __aenter__(self) -> AsyncDispatchClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()
