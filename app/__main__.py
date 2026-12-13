"""Container entrypoint: `python -m app`."""

from __future__ import annotations

import uvicorn

from app.config import Settings
from app.main import create_app


def main() -> int:
    settings = Settings()
    # Loopback is the trusted-proxy default (Plogger pattern): uvicorn only
    # honours X-Forwarded-* headers from trusted peers, so a client cannot
    # spoof its address unless DISPATCH_TRUSTED_PROXIES names its proxy.
    trusted = ",".join(settings.trusted_proxies) or "127.0.0.1"
    uvicorn.run(
        create_app(settings),
        host=settings.bind_host,
        port=settings.bind_port,
        access_log=False,
        log_config=None,
        proxy_headers=True,
        forwarded_allow_ips=trusted,
        server_header=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
