"""Socket-level fake SMTP server shared by the email tests.

A real ``smtplib`` conversation runs against this threaded server, so the
transport path (EHLO, MAIL/RCPT, DATA, QUIT) is exercised without a provider.
No auth or TLS: tests that need those cover them at the unit level.
"""

from __future__ import annotations

import socketserver
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from app.config import Settings


class _FakeSmtpHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.wfile.write(b"220 fake ESMTP ready\r\n")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            command = line.decode("utf-8", "replace").strip()
            upper = command.upper()
            if upper.startswith(("EHLO", "HELO")):
                self.wfile.write(b"250-fake\r\n250 8BITMIME\r\n")
            elif upper.startswith(("MAIL FROM", "RCPT TO")):
                self.wfile.write(b"250 OK\r\n")
            elif upper == "DATA":
                self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                chunks: list[bytes] = []
                while True:
                    data_line = self.rfile.readline()
                    if data_line in (b".\r\n", b".\n", b""):
                        break
                    chunks.append(data_line)
                server = self.server
                assert isinstance(server, FakeSmtp)
                server.messages.append(b"".join(chunks))
                self.wfile.write(b"250 OK\r\n")
            elif upper == "QUIT":
                self.wfile.write(b"221 Bye\r\n")
                return
            else:
                self.wfile.write(b"250 OK\r\n")


class FakeSmtp(socketserver.ThreadingTCPServer):
    """Threaded SMTP server recording every DATA payload."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _FakeSmtpHandler)
        self.messages: list[bytes] = []

    @property
    def port(self) -> int:
        return int(self.server_address[1])


@contextmanager
def fake_smtp_server() -> Iterator[FakeSmtp]:
    server = FakeSmtp()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def smtp_settings(port: int, **overrides: object) -> Settings:
    """Email-enabled Settings pointing at a local SMTP server."""
    values: dict[str, object] = {
        "email_enabled": True,
        "smtp_host": "127.0.0.1",
        "smtp_port": port,
        "smtp_security": "none",
        "smtp_from_address": "dispatch@example.test",
        "smtp_from_name": "Dispatch Test",
        "smtp_username": "",
        "smtp_password": "",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]
