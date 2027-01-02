"""ADR 0023 suite-health gates: manifest, contracts, slow lane and gates.

Pure tests over the committed manifest and the repo-local gate scripts. They
keep the baseline honest: slow markers, invariant named tests, contract-surface
map, quarantine metadata and CI/verify wiring cannot drift silently.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import pytest

from tools import (
    check_diff_coverage,
    check_new_tests,
    check_runtime_budget,
    run_mutation,
    suite_health,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG = suite_health.load_config()
CI_PATH = ROOT / ".github" / "workflows" / "ci.yml"
NIGHTLY_PATH = ROOT / ".github" / "workflows" / "nightly.yml"
VERIFY_PATH = ROOT / "tools" / "verify.py"


def _test_exists(nodeid: str) -> bool:
    return suite_health.test_node_exists(nodeid, ROOT)


def _client_exports() -> set[str]:
    source = (ROOT / "clients/python/src/dispatch_client/__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets
            )
            and isinstance(node.value, (ast.List, ast.Tuple))
        ):
            names: set[str] = set()
            for element in node.value.elts:
                assert isinstance(element, ast.Constant) and isinstance(element.value, str)
                names.add(element.value)
            return names
    raise AssertionError("dispatch_client __all__ not found")


def _openapi_operations() -> set[str]:
    contract = json.loads((ROOT / "contracts/openapi-v1.json").read_text(encoding="utf-8"))
    return {
        operation["operationId"]
        for item in contract["paths"].values()
        for method, operation in item.items()
        if method in {"get", "post", "put", "delete", "patch"}
    }


def _mcp_tools() -> set[str]:
    golden = json.loads(
        (ROOT / "mcp/dispatch-mcp/tests/golden/tools.json").read_text(encoding="utf-8")
    )
    return set(golden)


def _webhook_events() -> set[str]:
    from app.vocabularies import WEBHOOK_EVENT_TYPES

    return set(WEBHOOK_EVENT_TYPES)


def _websocket_paths() -> set[str]:
    source = (ROOT / "app/realtime/router.py").read_text(encoding="utf-8")
    return set(re.findall(r'@router\.websocket\("([^"]+)"\)', source))


def _slow_marked_tests() -> set[str]:
    marked: set[str] = set()
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if isinstance(target, ast.Attribute) and target.attr == "slow":
                    marked.add(f"tests/{path.name}::{node.name}")
    return marked


def test_manifest_thresholds_invariants_and_mutation_floors_are_consistent() -> None:
    """Behavior: the manifest has valid thresholds, named invariants and honest mutation floors.

    Failure: a missing/expired threshold, unresolvable named test or a floor above
    its recorded measurement would let an ADR 0023 ratchet drift silently.
    """
    assert suite_health.quarantine_errors(CONFIG["quarantine"], date.today()) == []
    ratchets = CONFIG["ratchets"]
    assert 0 < ratchets["diff_coverage_min_percent"] <= 100
    assert ratchets["backend_pr_runtime_budget_seconds"] > 0
    assert ratchets["slow_lane_threshold_seconds"] > 0
    assert ratchets["per_test_call_cap_seconds"] >= ratchets["slow_lane_threshold_seconds"]
    assert 0 < ratchets["minimum_fast_lane_tests"] <= ratchets["soft_test_count_ceiling"]
    assert ratchets["soft_test_count_ceiling"] >= CONFIG["baseline"]["backend_full_suite_tests"]
    assert ratchets["maximum_skipped_tests"] >= 0
    assert (
        0 < CONFIG["baseline"]["fast_lane_seconds"] < ratchets["backend_pr_runtime_budget_seconds"]
    )
    assert CONFIG["baseline"]["fast_lane_passed"] >= ratchets["minimum_fast_lane_tests"]
    assert CONFIG["adr"] == "docs/decisions/0023-test-suite-right-sizing.md"

    categories = {entry["category"] for entry in CONFIG["invariants"]}
    assert {
        "authorization",
        "authentication",
        "secret-storage",
        "data-integrity",
        "migrations",
        "backup-restore",
        "retention-redaction",
        "idempotency-concurrency",
        "realtime",
    } <= categories
    for entry in CONFIG["invariants"]:
        assert _test_exists(entry["test"]), entry

    floors = CONFIG["mutation_floors"]
    baseline_mutation = CONFIG["baseline"]["mutation"]
    assert floors, "mutation_floors must be non-empty"
    assert set(floors) == set(baseline_mutation)
    for module, spec in floors.items():
        assert (ROOT / module).is_file(), module
        assert 0 < spec["floor_percent"] <= 100
        assert spec["measured_percent"] >= spec["floor_percent"]
        assert spec["tests"], module
        assert spec["measured_percent"] == baseline_mutation[module]["score_percent"]
        assert spec["floor_percent"] == baseline_mutation[module]["floor_percent"]
        for selection in spec["tests"]:
            path_part = selection.split("::", 1)[0]
            assert (ROOT / path_part).is_file(), selection
            if "::" in selection:
                assert _test_exists(selection), selection


def test_contract_surface_map_covers_public_surfaces() -> None:
    """Behavior: every public surface entry maps to at least one existing named test.

    Failure: a new route/tool/export/event could ship without a mapped
    regression test and the contract-surface ratchet would not notice.
    """
    surface = CONFIG["contract_surface"]
    assert set(surface) == {
        "openapi_v1",
        "mcp_tools",
        "client_exports",
        "webhook_events",
        "websocket_paths",
    }
    assert set(surface["openapi_v1"]) == _openapi_operations()
    assert set(surface["mcp_tools"]) == _mcp_tools()
    assert set(surface["client_exports"]) == _client_exports()
    assert set(surface["webhook_events"]) == _webhook_events()
    assert set(surface["websocket_paths"]) == _websocket_paths()
    for family, entries in surface.items():
        assert entries, family
        for name, tests in entries.items():
            assert tests, (family, name)
            for nodeid in tests:
                assert _test_exists(nodeid), (family, name, nodeid)


def test_contract_surface_mappings_are_evidence_backed() -> None:
    """Behavior: OpenAPI/event/export mappings point at tests whose source exercises them.

    Failure: a route, event or export could be mapped by name heuristic to a test
    that never calls or asserts the surface.
    """
    operations = suite_health.openapi_operations(ROOT)
    for operation_id, (method, path) in operations.items():
        nodeids = CONFIG["contract_surface"]["openapi_v1"][operation_id]
        assert any(
            suite_health.operation_covered_by_test_node(nodeid, method, path, ROOT)
            for nodeid in nodeids
        ), f"{operation_id} has no mapped test exercising {method} {path}"
    for nodeid in set(CONFIG["contract_surface"]["client_exports"]["DispatchClient"]):
        source = suite_health.test_evidence_source(nodeid, ROOT) or ""
        assert "dispatch_client.__all__" in source
    for tests in CONFIG["contract_surface"]["webhook_events"].values():
        for nodeid in tests:
            source = suite_health.test_evidence_source(nodeid, ROOT) or ""
            assert "WEBHOOK_EVENT_TYPES" in source or "WebhookEventType" in source
    for tests in CONFIG["contract_surface"]["websocket_paths"].values():
        for nodeid in tests:
            source = suite_health.test_evidence_source(nodeid, ROOT) or ""
            assert "/ws" in source


def test_slow_lane_markers_match_the_manifest() -> None:
    """Behavior: the pytest slow marker decorates exactly the manifest slow-lane tests.

    Failure: a slow test left in the PR lane (or a manifest entry no longer
    marked) would break the runtime budget or the nightly slow lane silently.
    """
    assert _slow_marked_tests() == set(CONFIG["slow_lane"]["tests"])
    assert CONFIG["slow_lane"]["marker"] == "slow"
    for nodeid in CONFIG["slow_lane"]["tests"]:
        assert _test_exists(nodeid), nodeid
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"slow: test in the nightly slow lane (ADR 0023 runtime budget)"' in pyproject


def test_runtime_budget_checker_passes_and_flags_violations(tmp_path: Path) -> None:
    """Behavior: the runtime checker accepts a valid report and flags budget/cap/leak failures.

    Failure: the budget gate could silently pass an over-budget, failing,
    skipped, short or inconsistent report, a slow-lane leak, an expired
    quarantine entry or an unbounded test count.
    """
    ratchets = CONFIG["ratchets"]
    base_config = copy.deepcopy(CONFIG)
    base_config["ratchets"]["minimum_fast_lane_tests"] = 1

    def report(
        total: float,
        case_time: float,
        name: str = "test_ok",
        classname: str = "tests.test_reordering",
        tests_count: int | None = None,
        failures: int = 0,
        errors: int = 0,
        skipped: int = 0,
        cases: list[dict[str, str]] | None = None,
    ) -> Path:
        case_list = cases or [
            {"classname": classname, "name": name, "time": str(case_time)},
        ]
        suite_tests = len(case_list) if tests_count is None else tests_count
        root = ET.Element("testsuites")
        suite = ET.SubElement(
            root,
            "testsuite",
            {
                "name": "pytest",
                "tests": str(suite_tests),
                "time": str(total),
                "failures": str(failures),
                "errors": str(errors),
                "skipped": str(skipped),
            },
        )
        for case in case_list:
            ET.SubElement(suite, "testcase", case)
        path = tmp_path / f"{total}-{case_time}-{name}-{suite_tests}.xml"
        path.write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")
        return path

    assert (
        check_runtime_budget.check_report(
            report(ratchets["backend_pr_runtime_budget_seconds"] - 1, 0.1), base_config
        )
        == []
    )
    over = check_runtime_budget.check_report(
        report(ratchets["backend_pr_runtime_budget_seconds"] + 10, 0.1), base_config
    )
    assert any("exceeds PR budget" in error for error in over)
    slow_case = check_runtime_budget.check_report(
        report(1.0, ratchets["per_test_call_cap_seconds"] + 1), base_config
    )
    assert any("cap" in error for error in slow_case)
    leaked = check_runtime_budget.check_report(
        report(1.0, 0.1, "test_committed_openapi_json_is_fresh", "tests.test_openapi_freshness"),
        {
            **base_config,
            "slow_lane": {
                "marker": "slow",
                "tests": ["tests/test_openapi_freshness.py::test_committed_openapi_json_is_fresh"],
            },
        },
    )
    assert any("slow-lane test ran" in error for error in leaked)

    param_config = copy.deepcopy(base_config)
    param_config["slow_lane"]["tests"] = ["tests/test_suite_health.py::test_param_leak"]
    leaked_param = check_runtime_budget.check_report(
        report(1.0, 0.1, "test_param_leak[one-two]", "tests.test_suite_health"), param_config
    )
    assert any("slow-lane test ran" in error for error in leaked_param)

    class_config = copy.deepcopy(base_config)
    class_config["slow_lane"]["tests"] = ["tests/test_suite_health.py::TestLeak::test_method_leak"]
    leaked_class = check_runtime_budget.check_report(
        report(1.0, 0.1, "test_method_leak[param]", "tests.test_suite_health.TestLeak"),
        class_config,
    )
    assert any("slow-lane test ran" in error for error in leaked_class)

    over_ceiling = check_runtime_budget.check_report(
        report(1.0, 0.1, tests_count=ratchets["soft_test_count_ceiling"] + 1), base_config
    )
    assert any("exceeds ceiling" in error for error in over_ceiling)

    too_few_config = copy.deepcopy(CONFIG)
    too_few_config["ratchets"]["minimum_fast_lane_tests"] = 2
    too_few = check_runtime_budget.check_report(report(1.0, 0.1), too_few_config)
    assert any("below the minimum" in error for error in too_few)

    zero_tests = check_runtime_budget.check_report(
        report(1.0, 0.1, tests_count=0, cases=[]), too_few_config
    )
    assert any("below the minimum" in error for error in zero_tests)

    failing = check_runtime_budget.check_report(
        report(
            1.0,
            0.1,
            failures=1,
            cases=[
                {
                    "classname": "tests.test_reordering",
                    "name": "test_ok",
                    "time": "0.1",
                    "failure": "boom",
                }
            ],
        ),
        base_config,
    )
    assert any("failing testcase" in error for error in failing)
    erroring = check_runtime_budget.check_report(report(1.0, 0.1, errors=1), base_config)
    assert any("error(s)" in error for error in erroring)
    skipped = check_runtime_budget.check_report(report(1.0, 0.1, skipped=1), base_config)
    assert any("skipped/xfailed" in error for error in skipped)
    inconsistent = check_runtime_budget.check_report(report(1.0, 0.1, tests_count=2), base_config)
    assert any("count mismatch" in error for error in inconsistent)

    quarantine_config = copy.deepcopy(base_config)
    quarantine_config["quarantine"] = [
        {"test": "tests/test_suite_health.py::test_quarantine", "expires": "2020-01-01"}
    ]
    quarantine_errors = check_runtime_budget.check_report(
        report(1.0, 0.1, "test_ok"), quarantine_config
    )
    assert any("quarantine" in error for error in quarantine_errors)


def test_diff_coverage_ratchet_uses_only_changed_app_lines() -> None:
    """Behavior: changed executable app/ lines are measured and new files fail closed.

    Failure: the diff-coverage gate could count untouched lines, ignore a new
    untested file, or pass below its configured minimum.
    """
    coverage = {
        "files": {
            "app/x.py": {
                "executed_lines": [1, 2],
                "missing_lines": [3],
                "excluded_lines": [4],
            }
        }
    }
    percent, errors = check_diff_coverage.evaluate(
        coverage, {"app/x.py": {1, 2, 4}, "tests/test_x.py": {1}}, 80
    )
    assert percent == 100.0 and errors == []

    percent, errors = check_diff_coverage.evaluate(coverage, {"app/x.py": {1, 2, 3}}, 80)
    assert percent == pytest.approx(66.7, abs=0.1)
    assert any("below 80%" in error for error in errors)

    percent, errors = check_diff_coverage.evaluate(coverage, {"app/new.py": {1, 2}}, 80)
    assert percent == 0.0
    assert any("app/new.py" in error for error in errors)

    percent, errors = check_diff_coverage.evaluate(
        {"files": {"app/x.py": {"executed_lines": [1], "missing_lines": [], "excluded_lines": []}}},
        {"tests/test_x.py": {1}},
        80,
    )
    assert percent is None and errors == []


def test_new_test_justification_rejects_unjustified_and_mock_only_tests() -> None:
    """Behavior: the new-test gate requires Behavior:/Failure: and an observable assertion.

    Failure: a new tautological, assertion-free or unexplained test could enter
    the suite without naming the behavior and failure mode it protects.
    """
    path = ROOT / "tests" / "test_example.py"
    missing = "def test_missing():\n    assert 1 == 1\n"
    errors = check_new_tests.python_test_errors(path, missing, {1})
    assert any("Behavior: and Failure:" in error for error in errors)

    valid = (
        "def test_valid():\n"
        '    """Behavior: rejects empty keys.\n'
        "    Failure: empty keys are stored or accepted.\n"
        '    """\n'
        "    assert response.status_code == 422\n"
    )
    assert check_new_tests.python_test_errors(path, valid, {1}) == []

    tautology = (
        'def test_tautology():\n    """Behavior: x.\n    Failure: y.\n    """\n    assert True\n'
    )
    errors = check_new_tests.python_test_errors(path, tautology, {1})
    assert any("tautological" in error for error in errors)

    no_assertion = (
        "def test_mock_only():\n"
        '    """Behavior: x.\n'
        "    Failure: y.\n"
        '    """\n'
        "    client.post.assert_called_once_with('/x')\n"
    )
    errors = check_new_tests.python_test_errors(path, no_assertion, {1})
    assert any("observable assertion" in error for error in errors)

    awaited_mock = (
        "def test_awaited_mock_only():\n"
        '    """Behavior: x.\n'
        "    Failure: y.\n"
        '    """\n'
        "    client.post.assert_awaited_once_with('/x')\n"
    )
    errors = check_new_tests.python_test_errors(path, awaited_mock, {1})
    assert any("observable assertion" in error for error in errors)

    constant_comparison = (
        "def test_constant_compare():\n"
        '    """Behavior: x.\n'
        "    Failure: y.\n"
        '    """\n'
        "    assert 1 == 1\n"
    )
    errors = check_new_tests.python_test_errors(path, constant_comparison, {1})
    assert any("constant comparison" in error for error in errors)

    ts_path = ROOT / "web" / "src" / "example.test.ts"
    ts_lines = ["it('works', () => {", "  expect(1).toBe(1)", "})"]
    assert check_new_tests.ts_test_errors(ts_path, ts_lines, {1}) != []
    documented = [
        "// Behavior: rejects empty input",
        "// Failure: empty input is accepted",
        "it('works', () => {",
        "  expect(1).toBe(1)",
        "})",
    ]
    assert check_new_tests.ts_test_errors(ts_path, documented, {3}) == []


def test_quarantine_validation_requires_owner_expiry_and_reason(tmp_path: Path) -> None:
    """Behavior: quarantine entries need owner, reason, expiry and an existing marked test.

    Failure: an ownerless/expired quarantine or a nonexistent/unmarked test would
    hide a flaky test indefinitely.
    """
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_quarantine_example.py").write_text(
        "import pytest\n\n"
        "def test_flaky():\n"
        "    assert True\n\n"
        "@pytest.mark.quarantine(reason='flake')\n"
        "def test_marked():\n"
        "    assert True\n\n"
        "class TestMarked:\n"
        "    @pytest.mark.quarantine(reason='flake')\n"
        "    def test_method(self):\n"
        "        assert True\n",
        encoding="utf-8",
    )
    assert suite_health.quarantine_errors([], date(2027, 1, 2), tmp_path) == []
    entry = {
        "test": "tests/test_quarantine_example.py::test_marked",
        "owner": "maintainer",
        "reason": "upstream timing flake",
        "expires": "2027-03-01",
    }
    assert suite_health.quarantine_errors([entry], date(2027, 1, 2), tmp_path) == []
    class_entry = {
        **entry,
        "test": "tests/test_quarantine_example.py::TestMarked::test_method",
    }
    assert suite_health.quarantine_errors([class_entry], date(2027, 1, 2), tmp_path) == []
    assert suite_health.test_node_exists(class_entry["test"], tmp_path)
    errors = suite_health.quarantine_errors(
        [
            {**entry, "owner": "", "reason": "", "expires": "2020-01-01"},
            {**entry, "test": "tests/test_quarantine_example.py::test_flaky"},
            {
                **entry,
                "test": "tests/test_quarantine_example.py::test_missing",
            },
        ],
        date(2027, 1, 2),
        tmp_path,
    )
    assert any("named owner" in error for error in errors)
    assert any("reason" in error for error in errors)
    assert any("expired" in error for error in errors)
    assert any("lacks @pytest.mark.quarantine" in error for error in errors)
    assert any("does not exist" in error for error in errors)


def test_mutation_score_counts_kills_and_timeouts() -> None:
    """Behavior: mutation score counts killed and timeout outcomes over all mutants.

    Failure: a timeout or no-tests mutant could be miscounted and let a floor pass falsely.
    """
    killed, total, percent = run_mutation.mutation_score(
        [
            {"test_outcome": "killed"},
            {"test_outcome": "timeout"},
            {"test_outcome": "survived"},
            {"test_outcome": "no_tests"},
        ]
    )
    assert (killed, total) == (2, 4)
    assert percent == 50.0
    assert run_mutation.mutation_score([]) == (0, 0, 0.0)


def test_ci_and_verify_wire_the_suite_health_ratchets() -> None:
    """Behavior: CI, verify and nightly expose every ADR 0023 ratchet gate.

    Failure: a ratchet script or workflow step could be dropped from the enforced path silently.
    """
    ci_text = CI_PATH.read_text(encoding="utf-8")
    for command in (
        'coverage run --branch --source=app -m pytest -q -m "not slow"',
        "tools/check_runtime_budget.py pytest-report.xml",
        "tools/check_diff_coverage.py coverage.json",
        "tools/check_new_tests.py",
    ):
        assert command in ci_text, command
    verify_text = VERIFY_PATH.read_text(encoding="utf-8")
    for command in (
        "tools/check_runtime_budget.py pytest-report.xml",
        "tools/check_diff_coverage.py coverage.json",
        "tools/check_new_tests.py",
    ):
        assert command in verify_text, command
    nightly = NIGHTLY_PATH.read_text(encoding="utf-8")
    assert "pytest -q -m slow" in nightly
    assert "tools/run_mutation.py" in nightly
    assert "schedule:" in nightly
    assert "workflow_dispatch:" in nightly


def test_contract_source_evidence_correlates_method_and_path() -> None:
    """Behavior: source evidence only matches when the same HTTP call has the method and URL.

    Failure: a path string plus an unrelated method call could falsely satisfy a route mapping.
    """
    post_only = (
        "async def test_x(client):\n"
        '    await client.post("/api/v1/settings")\n'
        '    await client.get("/api/v1/projects/1/tasks")\n'
    )
    assert not suite_health.operation_covered_by_test_source("GET", "/api/v1/settings", post_only)
    assert suite_health.operation_covered_by_test_source("POST", "/api/v1/settings", post_only)
    get_only = 'async def test_y(client):\n    await client.get("/api/v1/settings")\n'
    assert not suite_health.operation_covered_by_test_source("POST", "/api/v1/settings", get_only)
    assert suite_health.operation_covered_by_test_source("GET", "/api/v1/settings", get_only)


def test_documented_runtime_budget_matches_the_manifest() -> None:
    """Behavior: the runtime budget documented in docs/testing.md equals the manifest ratchet.

    Failure: docs and the enforced manifest threshold drift apart.
    """
    text = (ROOT / "docs" / "testing.md").read_text(encoding="utf-8")
    match = re.search(r"PR-lane runtime budget[^0-9]*(\d+)\s*s", text)
    assert match is not None, "docs/testing.md has no documented PR-lane runtime budget"
    assert int(match.group(1)) == CONFIG["ratchets"]["backend_pr_runtime_budget_seconds"]
    cap = re.search(r"enforced per-test cap[^0-9]*(\d+)\s*s", text)
    assert cap is not None, "docs/testing.md has no documented per-test cap"
    assert int(cap.group(1)) == CONFIG["ratchets"]["per_test_call_cap_seconds"]


def test_nightly_jobs_are_gated_to_their_own_schedules() -> None:
    """Behavior: the nightly slow and mutation jobs each run only on their intended cron/dispatch.

    Failure: two schedule entries would run the slow job twice on Monday or fire mutation daily.
    """
    text = NIGHTLY_PATH.read_text(encoding="utf-8")
    slow_block = text.split("  slow:", 1)[1].split("  mutation:", 1)[0]
    mutation_block = text.split("  mutation:", 1)[1]
    assert "github.event.schedule == '17 3 * * *'" in slow_block
    assert "github.event.schedule == '43 4 * * 1'" in mutation_block
    assert "workflow_dispatch" in slow_block
    assert "workflow_dispatch" in mutation_block
