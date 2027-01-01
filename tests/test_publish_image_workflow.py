"""Publish-image workflow parity: the root app image ships from main.

`.github/workflows/publish-dispatch-image.yml` builds the repo-root
Dockerfile and pushes `ghcr.io/jakeperalta7/dispatch:latest` plus an
immutable `sha-<commit>` tag on every push to main (and manual dispatch).
The sha tag must exist for every main commit so pull-based/IaC deploys can
pin any main SHA, so there is deliberately no path filter on `push`.

The workflow mirrors the dispatch-mcp release template: it is gated on
the reusable `ci.yml` via workflow_call, uses the same SHA-pinned action
set, grants only `contents: read` at the workflow level and
`contents: read` + `packages: write` on the publishing job, keeps a
non-cancellable concurrency group distinct from standalone CI, and
attaches sbom/provenance attestations to the Buildx push. The root
Dockerfile COPYs the `web/icons` git submodule, so the checkout must
populate submodules.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "publish-dispatch-image.yml"
CI_PATH = ROOT / ".github" / "workflows" / "ci.yml"
DOCKERFILE_PATH = ROOT / "Dockerfile"
IMAGE = "ghcr.io/jakeperalta7/dispatch"

# Same template SHA set as the dispatch-mcp release workflow.
EXPECTED_PINS = {
    "actions/checkout": "3d3c42e5aac5ba805825da76410c181273ba90b1",
    "docker/setup-buildx-action": "f87e5991a6d7451dcb8d9637bfbc97413f497069",
    "docker/login-action": "8aa5831fb8d48d8f76594c7ddde61ae58019f550",
    "docker/build-push-action": "c3c9e263c25d99ce0380d002d59b67737d91b0dc",
}

_USES_LINE = re.compile(r"^\s*-\s+uses:\s+(\S+)(?:\s+#.*)?\s*$")
_PINNED_USES = re.compile(r"^[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
_RUN_LINE = re.compile(r"^\s*(?:-\s+)?run\s*:")


def _workflow_text() -> str:
    return WORKFLOW_PATH.read_text(encoding="utf-8")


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


def _head(text: str) -> str:
    return text.split("jobs:", 1)[0]


def _permissions_from(pattern: re.Pattern[str], block: str, label: str) -> dict[str, str]:
    match = pattern.search(block)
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
    pattern = re.compile(r"^permissions:\n((?:^  [\w-]+: [\w]+\n?)+)", re.MULTILINE)
    return _permissions_from(pattern, _head(text), "workflow top level")


def test_workflow_triggers_on_main_push_and_manual_dispatch_without_path_filter() -> None:
    head = _head(_workflow_text())
    assert "  push:\n    branches: [main]\n" in head
    assert "  workflow_dispatch:\n" in head
    # The sha- tag must exist for every main commit for pull-based deploys.
    assert "paths:" not in head


def test_workflow_gated_on_reusable_ci() -> None:
    text = _workflow_text()
    ci_text = CI_PATH.read_text(encoding="utf-8")
    assert "workflow_call:" in ci_text
    ci_block = _job_block(text, "ci")
    assert "uses: ./.github/workflows/ci.yml" in ci_block
    docker_block = _job_block(text, "docker")
    assert re.search(r"^\s+needs:\s+ci\s*$", docker_block, re.MULTILINE) is not None


def test_publish_job_is_guarded_to_main() -> None:
    docker_block = _job_block(_workflow_text(), "docker")
    assert (
        re.search(
            r"^\s+if:\s+github\.ref\s*==\s*'refs/heads/main'\s*$",
            docker_block,
            re.MULTILINE,
        )
        is not None
    )


def test_workflow_tags_latest_and_commit_sha() -> None:
    text = _workflow_text()
    assert f"{IMAGE}:latest" in text
    assert f"{IMAGE}:sha-${{{{ github.sha }}}}" in text
    assert "ghcr.io/jakeperalta7/dispatch-mcp" not in text


def test_workflow_builds_root_dockerfile_with_submodule_checkout() -> None:
    text = _workflow_text()
    docker_block = _job_block(text, "docker")
    assert DOCKERFILE_PATH.is_file()
    assert re.search(r"^\s+context:\s+\.\s*$", docker_block, re.MULTILINE) is not None
    assert re.search(r"^\s+file:\s+Dockerfile\s*$", docker_block, re.MULTILINE) is not None
    assert re.search(r"^\s+push:\s+true\s*$", docker_block, re.MULTILINE) is not None
    checkout = docker_block[docker_block.index("actions/checkout@") :]
    assert re.search(r"^\s+submodules:\s+true\s*$", checkout, re.MULTILINE) is not None
    assert re.search(r"^\s+persist-credentials:\s+false\s*$", checkout, re.MULTILINE) is not None


def test_action_pins_match_release_template_per_occurrence_and_count() -> None:
    uses = _step_uses(_workflow_text())
    assert uses, "parsed no uses actions from publish-dispatch-image.yml"
    assert all(_PINNED_USES.match(use) for use in uses), uses
    assert len(uses) == 4
    assert {ref.partition("@")[0] for ref in uses} == set(EXPECTED_PINS)
    for ref in uses:
        action, _, pin = ref.partition("@")
        assert pin == EXPECTED_PINS[action], f"{action} pin drifted from template: {ref}"


def test_workflow_concurrency_is_distinct_and_not_cancellable() -> None:
    text = _workflow_text()
    ci_text = CI_PATH.read_text(encoding="utf-8")
    match = re.search(r"^\s+group:\s+(.+?)\s*$", text, re.MULTILINE)
    assert match is not None, "no concurrency group found"
    group = match.group(1)
    assert group.startswith("publish-dispatch-image-")
    assert "${{ github.workflow }}" not in group
    assert "github.ref" in group
    assert not group.startswith("publish-dispatch-mcp-")
    assert not group.startswith("publish-dispatch-client-")
    ci_match = re.search(r"^\s+group:\s+(.+?)\s*$", ci_text, re.MULTILINE)
    assert ci_match is not None
    assert ci_match.group(1) != group
    assert len(re.findall(r"^  cancel-in-progress:\s*false\s*$", text, re.MULTILINE)) == 1
    assert not re.search(r"cancel-in-progress:\s*true", text)


def test_workflow_permissions_are_least_privilege() -> None:
    text = _workflow_text()
    assert _top_level_permissions(text) == {"contents": "read"}
    assert "permissions:" not in _job_block(text, "ci")
    # Publishing job replaces (not extends) the floor; no id-token/write
    # is needed because attestations ride the registry grant.
    assert _job_permissions(text, "docker") == {"contents": "read", "packages": "write"}
    assert not re.search(r"contents:\s*write", text)


def test_workflow_attaches_sbom_and_provenance_and_has_no_run_steps() -> None:
    text = _workflow_text()
    docker_block = _job_block(text, "docker")
    assert len(re.findall(r"^\s+sbom:\s+true\s*$", text, re.MULTILINE)) == 1
    assert len(re.findall(r"^\s+provenance:\s+true\s*$", text, re.MULTILINE)) == 1
    assert re.search(r"^\s+sbom:\s+true\s*$", docker_block, re.MULTILINE) is not None
    assert re.search(r"^\s+provenance:\s+true\s*$", docker_block, re.MULTILINE) is not None
    assert "timeout-minutes: 30" in docker_block
    assert [line for line in text.splitlines() if _RUN_LINE.match(line)] == []
