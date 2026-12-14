"""Release-workflow parity (D14b): dispatch-mcp publishes a version tag.

The release workflow deliberately has no run steps and uses only
SHA-pinned actions, so the version image tag is a literal. These
tests pin that literal to the version in mcp/dispatch-mcp/pyproject.toml
(and to _version.py) so a version bump cannot silently leave a stale
tag behind, and pin the no-run-steps / SHA-pinned-actions properties.

The publish job is gated on CI: the ci job calls
.github/workflows/ci.yml via workflow_call (Ampy3 shape) and the
publish job needs it, so dispatch-mcp tests must pass before an image
is pushed. That job-level uses: is a local reusable-workflow call,
not a step action, so the pinned-action assertion below still covers
every step uses:; the gate shape itself is pinned by
test_release_publish_needs_ci_gate.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE_PATH = ROOT / ".github" / "workflows" / "release.yml"
CI_PATH = ROOT / ".github" / "workflows" / "ci.yml"
PYPROJECT_PATH = ROOT / "mcp" / "dispatch-mcp" / "pyproject.toml"
VERSION_PATH = ROOT / "mcp" / "dispatch-mcp" / "src" / "dispatch_mcp" / "_version.py"
IMAGE = "ghcr.io/jakeperalta7/dispatch-mcp"

_USES_LINE = re.compile(r"^\s*-\s+uses:\s+(\S+)(?:\s+#.*)?\s*$")
_PINNED_USES = re.compile(r"^[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
_RUN_LINE = re.compile(r"^\s*(?:-\s+)?run\s*:")


def _pyproject_version() -> str:
    parsed = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    version = parsed["project"]["version"]
    assert isinstance(version, str) and version
    return version


def test_release_tags_include_pyproject_version() -> None:
    text = RELEASE_PATH.read_text(encoding="utf-8")
    version = _pyproject_version()
    assert f"{IMAGE}:latest" in text
    assert f"{IMAGE}:{version}" in text
    assert f"{IMAGE}:sha-" in text
    assert "github.sha" in text


def test_version_tag_literal_matches_version_py() -> None:
    match = re.search(r'__version__ = "([^"]+)"', VERSION_PATH.read_text(encoding="utf-8"))
    assert match is not None
    assert match.group(1) == _pyproject_version()


def test_release_workflow_has_no_run_steps_and_only_pinned_actions() -> None:
    lines = RELEASE_PATH.read_text(encoding="utf-8").splitlines()
    assert not [line for line in lines if _RUN_LINE.match(line)]
    uses = [match.group(1) for line in lines if (match := _USES_LINE.match(line)) is not None]
    assert uses, "parsed no uses actions from release.yml"
    assert all(_PINNED_USES.match(use) for use in uses), uses


def _concurrency_group(text: str) -> str:
    match = re.search(r"^\s+group:\s+(.+?)\s*$", text, re.MULTILINE)
    assert match is not None, "no concurrency group found"
    return match.group(1)


def test_release_publish_needs_ci_gate() -> None:
    text = RELEASE_PATH.read_text(encoding="utf-8")
    assert "uses: ./.github/workflows/ci.yml" in text
    assert re.search(r"^\s+needs:\s+ci\s*$", text, re.MULTILINE) is not None


def test_ci_and_release_concurrency_groups_differ() -> None:
    ci_text = CI_PATH.read_text(encoding="utf-8")
    release_text = RELEASE_PATH.read_text(encoding="utf-8")
    assert "workflow_call:" in ci_text
    assert _concurrency_group(ci_text) != _concurrency_group(release_text)
