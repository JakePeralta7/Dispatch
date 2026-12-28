"""Release-workflow parity (D14b + T21f): dispatch-mcp publishes a version tag.

The version image tag is a literal (no action extracts it), so these
tests pin that literal to the version in mcp/dispatch-mcp/pyproject.toml
(and to _version.py) so a version bump cannot silently leave a stale
tag behind. The same literal is pinned in the immutable-tag gate.

The only run: step in release.yml is that gate (fail-closed
"docker buildx imagetools inspect" with mktemp stderr capture, after
login and before build-push): an existing immutable tag is a graceful
publish skip (publish=false), an absent tag publishes normally
(publish=true), and unrecognised inspect errors still abort. Every step
uses: is SHA-pinned to the template set, per occurrence.

The publish job is gated on CI: the ci job calls
.github/workflows/ci.yml via workflow_call (Ampy3 shape) and the
publish job needs it, so dispatch-mcp tests must pass before an image
is pushed. That job-level uses: is a local reusable-workflow call,
not a step action, so the pinned-action assertions below still cover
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

# The template SHA set for the actions release.yml actually uses.
# astral-sh/setup-uv is not used in release.yml (only in the reusable
# ci.yml, whose pins are out of scope here), so it has no entry.
EXPECTED_PINS = {
    "actions/checkout": "3d3c42e5aac5ba805825da76410c181273ba90b1",
    "docker/setup-buildx-action": "f87e5991a6d7451dcb8d9637bfbc97413f497069",
    "docker/login-action": "8aa5831fb8d48d8f76594c7ddde61ae58019f550",
    "docker/build-push-action": "c3c9e263c25d99ce0380d002d59b67737d91b0dc",
}

_USES_LINE = re.compile(r"^\s*-\s+uses:\s+(\S+)(?:\s+#.*)?\s*$")
_PINNED_USES = re.compile(r"^[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
_RUN_LINE = re.compile(r"^\s*(?:-\s+)?run\s*:")


def _pyproject_version() -> str:
    parsed = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    version = parsed["project"]["version"]
    assert isinstance(version, str) and version
    return version


def _release_text() -> str:
    return RELEASE_PATH.read_text(encoding="utf-8")


def _step_uses(text: str) -> list[str]:
    return [
        match.group(1)
        for line in text.splitlines()
        if (match := _USES_LINE.match(line)) is not None
    ]


def _job_block(text: str, job: str) -> str:
    """Return the lines of one job under jobs: (2-space indent)."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line == f"  {job}:")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if re.match(r"^  [A-Za-z][\w-]*:\s*$", lines[i]):
            end = i
            break
    return "\n".join(lines[start:end])


def _permissions_from(block_pattern: re.Pattern[str], block: str, label: str) -> dict[str, str]:
    match = block_pattern.search(block)
    assert match is not None, f"{label} has no permissions block"
    permissions: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.strip().partition(": ")
        permissions[key] = value.strip()
    return permissions


def _job_permissions(text: str, job: str) -> dict[str, str]:
    pattern = re.compile(r"^    permissions:\n((?:^      [\w-]+: [\w]+\n?)+)", re.MULTILINE)
    return _permissions_from(pattern, _job_block(text, job), f"{job} job")


def _top_level_permissions(text: str) -> dict[str, str]:
    head = text.split("jobs:", 1)[0]
    pattern = re.compile(r"^permissions:\n((?:^  [\w-]+: [\w]+\n?)+)", re.MULTILINE)
    return _permissions_from(pattern, head, "workflow top level")


def _build_push_blocks(text: str) -> list[str]:
    """One block per build-push step, from its '- uses:' to the next step."""
    marker = "- uses: docker/build-push-action@"
    blocks: list[str] = []
    starts = [m.start() for m in re.finditer(re.escape(marker), text)]
    for start in starts:
        line_start = text.rfind("\n", 0, start) + 1
        next_step = text.find("\n      - ", start + len(marker))
        blocks.append(text[line_start:] if next_step == -1 else text[line_start:next_step])
    return blocks


def _gate_text(text: str) -> str:
    login_at = text.index("docker/login-action@")
    build_at = text.index("docker/build-push-action@")
    return text[login_at:build_at]


def test_release_tags_include_pyproject_version() -> None:
    text = _release_text()
    version = _pyproject_version()
    assert f"{IMAGE}:latest" in text
    assert f"{IMAGE}:{version}" in text
    assert f"{IMAGE}:sha-" in text
    assert "github.sha" in text


def test_version_tag_literal_matches_version_py() -> None:
    match = re.search(r'__version__ = "([^"]+)"', VERSION_PATH.read_text(encoding="utf-8"))
    assert match is not None
    assert match.group(1) == _pyproject_version()


def test_release_workflow_has_only_the_gate_run_step_and_only_pinned_actions() -> None:
    text = _release_text()
    lines = text.splitlines()
    run_lines = [line for line in lines if _RUN_LINE.match(line)]
    # The single run: step is the immutable version-tag gate.
    assert len(run_lines) == 1
    assert "Refuse to overwrite an immutable version tag" in text
    uses = _step_uses(text)
    assert uses, "parsed no uses actions from release.yml"
    assert all(_PINNED_USES.match(use) for use in uses), uses


def test_action_pins_match_template_per_occurrence_and_count() -> None:
    uses = _step_uses(_release_text())
    # checkout + setup-buildx + login + build-push, one step each.
    assert len(uses) == 4
    assert {ref.partition("@")[0] for ref in uses} == set(EXPECTED_PINS)
    for ref in uses:
        action, _, pin = ref.partition("@")
        assert pin == EXPECTED_PINS[action], f"{action} pin drifted from template: {ref}"


def _concurrency_group(text: str) -> str:
    match = re.search(r"^\s+group:\s+(.+?)\s*$", text, re.MULTILINE)
    assert match is not None, "no concurrency group found"
    return match.group(1)


def test_release_publish_needs_ci_gate() -> None:
    text = _release_text()
    assert "uses: ./.github/workflows/ci.yml" in text
    assert re.search(r"^\s+needs:\s+ci\s*$", text, re.MULTILINE) is not None


def test_ci_and_release_concurrency_groups_differ() -> None:
    ci_text = CI_PATH.read_text(encoding="utf-8")
    release_text = _release_text()
    assert "workflow_call:" in ci_text
    assert _concurrency_group(ci_text) != _concurrency_group(release_text)


def test_no_contents_write_anywhere() -> None:
    assert not re.search(r"contents:\s*write", _release_text())


def test_permissions_are_least_privilege() -> None:
    text = _release_text()
    # Workflow floor (inherited by the ci gate job, which only reads the
    # repo) plus exactly the publish job's grants. Job permissions
    # replace the floor, so the gate job demonstrably needs no more.
    assert _top_level_permissions(text) == {"contents": "read"}
    assert "permissions:" not in _job_block(text, "ci")
    assert _job_permissions(text, "docker") == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
    }


def test_sbom_and_provenance_on_every_build_push() -> None:
    text = _release_text()
    blocks = _build_push_blocks(text)
    assert blocks, "parsed no build-push steps from release.yml"
    for block in blocks:
        assert re.search(r"^\s+sbom:\s*true\s*$", block, re.MULTILINE)
        assert re.search(r"^\s+provenance:\s*true\s*$", block, re.MULTILINE)
    # Scoped per published image: counts match the build-push count.
    assert len(re.findall(r"^\s+sbom:\s*true\s*$", text, re.MULTILINE)) == len(blocks)
    assert len(re.findall(r"^\s+provenance:\s*true\s*$", text, re.MULTILINE)) == len(blocks)


def test_publish_not_cancellable_and_docker_times_out() -> None:
    text = _release_text()
    # Workflow-level: this workflow is the publish path (gate + docker),
    # and its group is distinct from standalone CI (see above).
    assert len(re.findall(r"^  cancel-in-progress:\s*false\s*$", text, re.MULTILINE)) == 1
    assert not re.search(r"cancel-in-progress:\s*true", text)
    assert "timeout-minutes: 20" in _job_block(text, "docker")


def test_immutable_gate_between_login_and_build() -> None:
    text = _release_text()
    login_at = text.index("docker/login-action@")
    gate_at = text.index("docker buildx imagetools inspect")
    build_at = text.index("docker/build-push-action@")
    assert login_at < gate_at < build_at
    gate = _gate_text(text)
    # The gate inspects the same literal version tag build-push publishes.
    assert f'image="{IMAGE}:{_pyproject_version()}"' in gate
    assert "id: tag_gate" in gate
    assert 'echo "publish=false" >> "$GITHUB_OUTPUT"' in gate
    assert 'echo "publish=true" >> "$GITHUB_OUTPUT"' in gate
    assert "::error::" in gate
    assert "exit 1" in gate
    # The floating :latest (and sha-) tags are retained by design.
    assert f"{IMAGE}:latest" in text


def test_build_push_is_gated_on_tag_gate_output() -> None:
    text = _release_text()
    blocks = _build_push_blocks(text)
    assert blocks, "parsed no build-push steps from release.yml"
    for block in blocks:
        assert "if: steps.tag_gate.outputs.publish == 'true'" in block


def test_immutable_gate_fails_closed() -> None:
    gate = _gate_text(_release_text())
    # stderr is captured to a file, never discarded to /dev/null.
    assert "mktemp" in gate
    assert '2>"$err_file"' in gate
    assert ">/dev/null 2>&1" not in gate
    # Success => tag exists: graceful skip (publish=false), no error/exit 1,
    # and the branch cannot fall through into the not-found branch.
    inspect_at = gate.index("docker buildx imagetools inspect")
    elif_at = gate.index("elif grep")
    else_at = gate.index("else")
    already_at = gate.index("already exists")
    assert inspect_at < already_at < elif_at
    success_branch = gate[inspect_at:elif_at]
    assert 'echo "publish=false" >> "$GITHUB_OUTPUT"' in success_branch
    assert "skipping image publish" in success_branch
    assert "exit 1" not in success_branch
    assert "::error::" not in success_branch
    # Only recognised not-found evidence proceeds (buildx "not found",
    # registry MANIFEST_UNKNOWN, HTTP 404) and sets publish=true.
    assert re.search(r"grep -Eiq 'not found\|manifest unknown\|404'", gate)
    assert elif_at < else_at
    elif_branch = gate[elif_at:else_at]
    assert 'echo "publish=true" >> "$GITHUB_OUTPUT"' in elif_branch
    # Fail-closed else branch: print captured stderr and abort.
    else_branch = gate[else_at:]
    assert "could not verify tag absence" in else_branch
    assert 'cat "$err_file"' in else_branch
    assert "::error::" in else_branch
    assert "exit 1" in else_branch
