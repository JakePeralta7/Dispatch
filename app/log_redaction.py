"""Fleet log-redaction policy on the shared ``quoin-web`` helpers.

Dispatch's part of the shared observability core (XAPP-05). The reusable
credential-shape rules, recursion into log values, record filter and scoped
exemptions come from the exact-pinned ``quoin-web`` package (ADR 0030). This
module keeps the host policy: Dispatch's placeholder, bootstrap log allowance
and public wrapper names.

The one scoped exemption is the first-run bootstrap emission itself
(``setup_token=%s`` on logger ``dispatch.auth.setup``, the single call site in
``app/auth/setup.py``): the operator retrieves the setup token by grepping the
logs (``docs/deployment.md``), and the token rotates per boot and is destroyed
once setup completes. Matching is exact on logger name and message template;
every other ``*_token=`` shape is redacted. The shared filter preserves only
the exempted token field: arguments, exception/stack text and extras remain
redacted. Tests pin both directions.

``app.logging_config`` re-exports the public names (``redact_text``,
``redact_value``, ``RedactionFilter``, ``RESERVED``) for the JSON formatter,
handler installation and uvicorn config.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from quoin_web import RESERVED as RESERVED
from quoin_web import LogExemption, RedactionPolicy
from quoin_web import RedactionFilter as _SharedRedactionFilter
from quoin_web import redact_text as _shared_redact_text
from quoin_web import redact_value as _shared_redact_value

BOOTSTRAP_LOGGER = "dispatch.auth.setup"
BOOTSTRAP_TEMPLATE = "setup_token=%s"
BOOTSTRAP_EXEMPTION = LogExemption(
    logger_name=BOOTSTRAP_LOGGER,
    message_template=BOOTSTRAP_TEMPLATE,
)

# Legacy host credential boundaries restored before the shared pass. quoin-web
# 0.1.0's unquoted key/value value stops at comma/semicolon/quotes (leaving a
# suffix unredacted) and its URL-userinfo password excludes raw ``?``/``#``
# (leaving the whole userinfo unredacted). Its public RedactionRule replacement
# is literal-only (no capture-group preservation), so the host policy extends
# the public ``redact_text`` hook with sensitive-key-scoped pre-rules and masks
# existing placeholders to keep the pipeline idempotent across filter and
# formatter passes.
_HOST_SENSITIVE_KEY = (
    r"(?:token|secret|password|passwd|pwd|credential|authorization|"
    r"api[_-]?key|access[_-]?token|cookie|session|csrf|master[_-]?key|"
    r"database[_-]?url|private[_-]?key)"
)
_HEADER_SENSITIVE_KEY = (
    r"(?:authorization|proxy[-_]?authorization|cookie|set[-_]?cookie|"
    r"x[-_]?api[-_]?key|x[-_]?auth[-_]?token)"
)
_HOST_KEY_VALUE = re.compile(
    rf"(?i)(?P<prefix>"
    rf"(?<![A-Za-z0-9_.-])[A-Za-z0-9_.-]*?{_HOST_SENSITIVE_KEY}[A-Za-z0-9_.-]*"
    rf"\s*[:=]\s*)"
    rf"(?P<value>(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s&])[^\s&]*)"
)
# Shared quoin-web 0.1.0 ``_HEADER_KEY_VALUE`` treats a quoted header key as
# whole-line and consumes JSON closing delimiters. Host pre-masks quoted
# header-style JSON segments so braces/brackets survive and secrets are
# replaced with the normal placeholder. The value branch is fail-closed:
# quoted values keep valid following JSON fields, while unquoted or
# quote-suffixed malformed values consume through to the actual closing
# object brace/newline (or following quoted field) so punctuation/bracket
# suffixes cannot leak.
_JSON_FIELD_SEPARATOR = r',\s*(?:"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')\s*:'
_QUOTED_HEADER_VALUE = (
    r'(?:"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|\[[^\]\r\n]*\])'
    r"(?:(?!" + _JSON_FIELD_SEPARATOR + r")[^}\r\n])*"
    r"|(?:(?!" + _JSON_FIELD_SEPARATOR + r")[^}\r\n])+"
)
_QUOTED_HEADER_KEY = re.compile(
    r"(?i)"
    r"(?P<prefix>(?:"
    r'"(?:\\.|[^"\\\n])*?' + _HEADER_SENSITIVE_KEY + r'(?:\\.|[^"\\\n])*?"'
    r"|'(?:\\.|[^'\\\n])*?" + _HEADER_SENSITIVE_KEY + r"(?:\\.|[^'\\\n])*?'"
    r")\s*:\s*)"
    r"(?P<value>" + _QUOTED_HEADER_VALUE + r")"
)
_LEGACY_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^/\s:@]+):([^@\s/]+)@")


class _DispatchRedactionPolicy(RedactionPolicy):
    """Shared policy plus Dispatch's legacy credential-shape boundaries.

    The shared pass still owns quoted-key, header/auth-line and expanded
    vocabulary rules; the host pre-rules restore the old sensitive-key value
    boundary (whitespace/``&``, including quotes and suffixes), raw ``?``/``#``
    URL-userinfo coverage and quoted header-style JSON delimiters. Existing
    placeholders are masked across the shared pass; a placeholder-prefixed
    sensitive value collapses to one placeholder rather than being trusted, so
    repeated redaction (record filter then JSON formatter, or repeated direct
    calls) is idempotent and preserves surrounding JSON braces/brackets. The
    regression tests in ``tests/test_log_redaction.py`` (and the
    package-default comparison in ``tests/test_quoin_web_adoption.py``) fail
    on a package bump if the public behavior changes.
    """

    def redact_text(self, text: str) -> str:
        header_base = "__QOIN_HEADER_"
        while header_base in text:
            header_base = "_" + header_base + "_"
        header_replacements: list[tuple[str, str]] = []

        def replace_quoted_header(match: re.Match[str]) -> str:
            token = f"{header_base}{len(header_replacements)}__"
            header_replacements.append((token, match.group("prefix") + self.placeholder))
            return token

        masked = _QUOTED_HEADER_KEY.sub(replace_quoted_header, text)

        sentinel_prefix = ",__QOIN_PLACEHOLDER_"
        while sentinel_prefix in masked:
            sentinel_prefix = "," + sentinel_prefix + "_"
        sentinel = sentinel_prefix + "0"
        masked = masked.replace(self.placeholder, sentinel)

        def replace_key_value(match: re.Match[str]) -> str:
            if match.group("value") == sentinel:
                return match.group(0)
            return match.group("prefix") + sentinel

        def replace_url_userinfo(match: re.Match[str]) -> str:
            if match.group(2) == sentinel:
                return match.group(0)
            return f"{match.group(1)}:{sentinel}@"

        masked = _HOST_KEY_VALUE.sub(replace_key_value, masked)
        masked = _LEGACY_URL_USERINFO.sub(replace_url_userinfo, masked)
        redacted = super().redact_text(masked)
        for token, replacement in header_replacements:
            redacted = redacted.replace(token, replacement)
        return redacted.replace(sentinel, self.placeholder)


#: Dispatch's shared redaction policy: default credential rules, restored
#: legacy boundaries and the one exact logger/template setup-token exemption.
POLICY = _DispatchRedactionPolicy(exemptions=(BOOTSTRAP_EXEMPTION,))


def redact_text(text: str) -> str:
    """Strip credential-shaped values from one string of log text."""
    return _shared_redact_text(text, policy=POLICY)


def redact_value(value: Any, key: str | None = None) -> Any:
    """Redact one extra/arg value; a secret-shaped key redacts it wholesale."""
    return _shared_redact_value(value, key, policy=POLICY)


def _is_bootstrap_emission(record: logging.LogRecord) -> bool:
    """Whether *record* is the single scoped setup-token bootstrap emission."""
    return BOOTSTRAP_EXEMPTION.matches(record)


class RedactionFilter(_SharedRedactionFilter):
    """Host filter defaulting to Dispatch's scoped redaction policy."""

    def __init__(self, name: str = "", *, policy: RedactionPolicy = POLICY) -> None:
        super().__init__(name, policy=policy)
