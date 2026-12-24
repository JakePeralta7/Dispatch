# dispatch-client

Python client for the Dispatch task-board REST API (`/api/v1`), maintained in
`clients/python` in the [Dispatch](https://github.com/JakePeralta7/Dispatch)
repository. Dispatch repo-wide documentation lives in the
[docs index](../../docs/README.md); the canonical API contract and generated
surface rules are in [`docs/api.md`](../../docs/api.md).

The client is layered: a transport layer (httpx behind injectable protocols),
an error hierarchy mapped to Dispatch's RFC 9457 problem envelope
(`detail`, `code`, `errors`), a
retry policy and pagination helpers, a declarative operation registry, an
ordered plugin chain, an executor that owns retries and error mapping, typed
resources and the `DispatchClient`/`AsyncDispatchClient` facades.

## Install

Python 3.14 or newer is required.

Distribution is tag-gated and operator-approved: `dispatch-client` is set up
for PyPI Trusted Publishing, but it is a pre-release until a
`dispatch-client-v<version>` tag runs that workflow with operator approval.
Nothing is claimed to be live on PyPI before then; build and consume the local
wheel (`uv build --no-sources` in this directory) until the release is
published.

Once the release is published, install the exact pin:

```console
uv add dispatch-client==1.1.0
```

or with pip:

```console
pip install dispatch-client==1.1.0
```

## Quick start

```python
from pydantic import SecretStr

from dispatch_client import DispatchClient, TaskCreate

with DispatchClient("https://dispatch.example.com", SecretStr("dispatch-token")) as client:
    me = client.auth.me()  # typed UserRead in me.data
    task = client.tasks.create(
        1,  # project id
        TaskCreate(title="Investigate missing tracks"),
        idempotency_key="ampy3-job-42",
    )
    views = client.saved_filters.list(project_id=1)  # typed ItemsSavedFilterRead
```

Every operation is also reachable through `client.execute("<operation id>", ...)`
(see `python -m dispatch_client.registry --check` for the table), and
`AsyncDispatchClient` mirrors the facade with `execute`/`aclose` for async
consumers.

## Transport quick start

```python
from dispatch_client import (
    HttpxSyncTransport,
    PreparedRequest,
    Timeout,
    normalize_base_url,
)

base_url = normalize_base_url("https://dispatch.example.com")  # ends in /api/v1
transport = HttpxSyncTransport()  # TLS verification on, redirects off
try:
    response = transport.send(
        PreparedRequest(
            method="GET",
            url=f"{base_url}/healthz",
            headers={"Accept": "application/json"},
            content=None,
            timeout=Timeout(read=10),
        )
    )
    print(response.status_code, response.request_id)
finally:
    transport.close()
```

`FakeTransport` and `make_response` from `dispatch_client.testing` let you
exercise the same code path without a network.

## Pinning for consumers

`dispatch-client` is a library distributed through PyPI Trusted Publishing
only after a `dispatch-client-v<version>` tag and operator approval, so treat
it as a pre-release until that workflow has run; no release is claimed to be
live before then. Its major version tracks the Dispatch API path major (1.x is
`/api/v1`). In committed manifests consumers declare an exact pin,
`dispatch-client==1.1.0`, and commit their lockfile; no ranges, path sources or
vendored copies. Until the release is published, verify against the locally
built wheel.

## License

MIT. See [LICENSE](LICENSE).
