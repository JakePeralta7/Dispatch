"""Container entrypoint: `python -m app` (serve) or `export-openapi`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import uvicorn

from app.config import Settings
from app.logging_config import uvicorn_log_config
from app.main import create_app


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
    """Write deterministic ``contracts/openapi-v1.json`` (sorted keys, indent 2).

    The web UI's generated TypeScript types (``web/src/api/schema.d.ts``)
    are built from this file by ``pnpm --dir web gen:api``; the verify
    freshness gate regenerates both and fails on any diff. With
    ``check=True`` the file is compared instead of written (exit 1 when
    stale). The target path derives from this file's location, so the
    command works from any cwd.
    """
    from app.main import app as fastapi_app

    target = Path(__file__).resolve().parents[1] / "contracts" / "openapi-v1.json"
    rendered = json.dumps(fastapi_app.openapi(), indent=2, sort_keys=True) + "\n"
    if check:
        stored = target.read_text(encoding="utf-8") if target.exists() else ""
        if stored != rendered:
            print(f"{target} is stale; run `python -m app export-openapi`.")
            return 1
        return 0
    target.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "export-openapi":
        raise SystemExit(export_openapi(check="--check" in sys.argv[2:]))
    raise SystemExit(main())
