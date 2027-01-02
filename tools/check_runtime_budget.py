"""Enforce the ADR 0023 runtime budget from a pytest JUnit report.

    uv run python tools/check_runtime_budget.py pytest-report.xml

Fails when the PR-lane suite exceeds the total runtime budget, falls below the
minimum expected fast-lane test count (or above the soft ceiling), contains
failures/errors or unexpected skips/xfails, has an inconsistent JUnit test
count, when a non-slow test's JUnit wall time exceeds the enforced per-test
cap, or when the quarantine register has an ownerless/expired entry. Slow
tests are marked with ``pytest.mark.slow`` and excluded from the PR lane; the
nightly workflow runs them instead.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import suite_health

_PARAM_RE = re.compile(r"\[.*\]$")


def _strip_params(name: str) -> str:
    return _PARAM_RE.sub("", name)


def _normalize_nodeid(nodeid: str) -> str:
    return "::".join(_strip_params(part) for part in nodeid.split("::"))


def _resolve_classname(classname: str) -> tuple[str, list[str]]:
    """Split a JUnit classname into a repo-relative test file and class parts."""
    parts = [part for part in classname.split(".") if part]
    for index in range(len(parts), 0, -1):
        candidate = "/".join(parts[:index]) + ".py"
        if (suite_health.ROOT / candidate).is_file():
            return candidate, parts[index:]
    return classname.replace(".", "/") + ".py", []


def _case_nodeids(case: ET.Element) -> tuple[set[str], str]:
    path, class_parts = _resolve_classname(case.attrib.get("classname", ""))
    function = _strip_params(case.attrib.get("name", ""))
    candidates = {f"{path}::{function}"}
    display = f"{path}::{function}"
    if class_parts:
        class_node = "::".join([*class_parts, function])
        candidates.add(f"{path}::{class_node}")
        display = f"{path}::{class_node}"
    return candidates, display


def check_report(path: Path, config: dict) -> list[str]:
    root = ET.parse(path).getroot()
    suite = root.find("testsuite") if root.tag == "testsuites" else root
    if suite is None:
        return ["report has no testsuite element"]
    ratchets = config["ratchets"]
    budget = float(ratchets["backend_pr_runtime_budget_seconds"])
    per_test_cap = float(ratchets["per_test_call_cap_seconds"])
    ceiling = int(ratchets["soft_test_count_ceiling"])
    minimum = int(ratchets["minimum_fast_lane_tests"])
    max_skipped = int(ratchets["maximum_skipped_tests"])
    slow = {_normalize_nodeid(key) for key in config["slow_lane"]["tests"]}
    errors: list[str] = []
    errors.extend(suite_health.quarantine_errors(config.get("quarantine", []), date.today()))
    total = float(suite.attrib.get("time", "0"))
    count = int(suite.attrib.get("tests", "0"))
    failures = int(suite.attrib.get("failures", "0"))
    report_errors = int(suite.attrib.get("errors", "0"))
    skipped = int(suite.attrib.get("skipped", "0"))
    cases = list(suite.iter("testcase"))
    case_failures = sum(
        1 for case in cases if case.find("failure") is not None or case.find("error") is not None
    )
    case_skips = sum(1 for case in cases if case.find("skipped") is not None)
    if count != len(cases):
        errors.append(
            f"report test count mismatch: suite tests={count} but {len(cases)} testcase elements"
        )
    if failures or report_errors or case_failures:
        errors.append(
            f"suite reports {failures} failure(s), {report_errors} error(s) and "
            f"{case_failures} failing testcase(s); the PR lane must be green"
        )
    total_skipped = max(skipped, case_skips)
    if total_skipped > max_skipped:
        errors.append(
            f"suite reports {total_skipped} skipped/xfailed test(s); "
            f"maximum allowed is {max_skipped} (fix or quarantine explicitly)"
        )
    if total > budget:
        errors.append(
            f"suite runtime {total:.1f}s exceeds PR budget {budget:.0f}s "
            "(optimize or move the slow test to the nightly lane)"
        )
    if count > ceiling:
        errors.append(
            f"collected test count {count} exceeds ceiling {ceiling}; "
            "consolidate tests or update the documented ceiling rationale"
        )
    if count < minimum:
        errors.append(
            f"collected test count {count} is below the minimum expected fast-lane "
            f"count {minimum}; the lane likely failed to collect or ran the wrong selection"
        )
    for case in cases:
        candidates, display = _case_nodeids(case)
        test_time = float(case.attrib.get("time", "0"))
        if slow & candidates:
            errors.append(f"slow-lane test ran in the PR lane: {display}")
        elif test_time > per_test_cap:
            errors.append(
                f"{display} took {test_time:.1f}s (cap {per_test_cap:.0f}s); "
                "optimize it or mark it pytest.mark.slow"
            )
    print(
        f"backend PR lane: {count} tests in {total:.1f}s "
        f"(minimum {minimum}, budget {budget:.0f}s, per-test cap {per_test_cap:.0f}s, "
        f"ceiling {ceiling})"
    )
    return errors


def main(argv: list[str]) -> int:
    report = Path(argv[1]) if len(argv) > 1 else suite_health.ROOT / "pytest-report.xml"
    if not report.exists():
        print(f"missing JUnit report: {report}", file=sys.stderr)
        return 1
    errors = check_report(report, suite_health.load_config())
    for error in errors:
        print(f"FAIL: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
