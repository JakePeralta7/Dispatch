"""Container entrypoint: `python -m app` (serve) or `export-openapi`."""

from __future__ import annotations

import sys
from pathlib import Path

import uvicorn

from app.config import Settings
from app.logging_config import uvicorn_log_config
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = ROOT / "contracts" / "openapi-v1.json"


def main() -> int:
    settings = Settings()
    # Exactly one forwarded-header authority (ADR 0019): Dispatch's own
    # request-time resolver (app.auth.net) driven by the UI-owned
    # trusted_proxies setting loaded in the lifespan. uvicorn's listener-level
    # proxy handling is explicitly disabled (its default is on) so the two
    # layers can never disagree.
    uvicorn.run(
        create_app(settings),
        host=settings.bind_host,
        port=settings.bind_port,
        access_log=False,
        log_config=uvicorn_log_config(settings.log_level),
        proxy_headers=False,
        server_header=False,
    )
    return 0


def export_openapi(*, check: bool = False) -> int:
    """Write or freshness-check deterministic ``contracts/openapi-v1.json``.

    The web UI's generated TypeScript types (``web/src/api/schema.d.ts``)
    are built from this file by ``pnpm --dir web gen:api``; the verify
    freshness gate regenerates both and fails on any diff. Rendering,
    LF-normalized writes and the ``--check`` exit status come from the
    exact-pinned ``quoin_devtools.openapi.export_openapi`` helper; Dispatch
    keeps its app import and repo-anchored contract path. That dev-only helper
    is imported lazily inside this function so serving the app (``python -m
    app``) never requires ``quoin-devtools`` in a production ``--no-dev`` image.
    The target path derives from this file's location, so the command works
    from any cwd.
    """
    from quoin_devtools.openapi import export_openapi as shared_export_openapi

    from app.main import app as fastapi_app

    return shared_export_openapi(
        OPENAPI_PATH,
        load_app=lambda: fastapi_app,
        check=check,
    )


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "export-openapi":
        raise SystemExit(export_openapi(check="--check" in sys.argv[2:]))
    raise SystemExit(main())
