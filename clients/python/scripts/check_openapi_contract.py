"""Cross-check the operation registry against the committed OpenAPI snapshot.

Reads ``contracts/openapi-v1.json`` from the Dispatch repository root (``ROOT`` is
``parents[3]``, the same anchor as ``generate_models.py``) and verifies:

- every registered ``(method, path)`` exists in the snapshot (a **failure**);
- a snapshot path not yet registered is a **warning** (the client grows
  incrementally);
- every path parameter is declared both on the operation and in the snapshot;
- every request/response model the registry references is a generated wire
  model that exists in the snapshot's schemas;
- the generated model's required fields are a subset of the snapshot schema's
  required fields (full schema equality is deliberately not asserted: Dispatch
  may add optional fields without breaking the client).

Generic report, schema-index, ref/path-parameter and model-check helpers come
from the exact-pinned ``quoin_devtools.client`` package; Dispatch keeps its
operation registry, contract path, ``/api/v1`` prefix and snapshot/model
policies. Exit code 0 when there are no failures, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from quoin_devtools.client import (
    ContractReport,
    check_generated_model,
    check_operation_path_parameters,
    schema_index,
)
from quoin_devtools.openapi import operations

from dispatch_client.models import _generated
from dispatch_client.operations import default_registry
from dispatch_client.registry import OperationRegistry
from dispatch_client.resources import typed_operation_ids

ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = ROOT / "contracts" / "openapi-v1.json"
API_PREFIX = "/api/v1"


def check_contract(registry: OperationRegistry, snapshot: Mapping[str, Any]) -> ContractReport:
    """Run every contract check for ``registry`` against ``snapshot``."""
    report = ContractReport(registered=len(registry), typed=typed_operation_ids())
    raw_paths = snapshot.get("paths")
    paths: Mapping[str, Any] = raw_paths if isinstance(raw_paths, Mapping) else {}
    components = snapshot.get("components")
    schemas = components.get("schemas") if isinstance(components, Mapping) else None
    schema_index_map = schema_index(schemas if isinstance(schemas, Mapping) else {})
    registered_routes: set[tuple[str, str]] = set()

    for operation in registry:
        key = f"{API_PREFIX}{operation.path}"
        method = operation.method.lower()
        registered_routes.add((operation.method.upper(), key))
        path_item = paths.get(key)
        document = path_item.get(method) if isinstance(path_item, Mapping) else None
        if not isinstance(document, Mapping):
            report.failures.append(
                f"{operation.id}: {operation.method} {key} is missing from "
                "contracts/openapi-v1.json"
            )
            continue
        check_operation_path_parameters(
            report,
            operation_id=operation.id,
            path=key,
            operation_params=operation.path_params,
            document=document,
            path_item=path_item if isinstance(path_item, Mapping) else None,
            snapshot=snapshot,
        )
        _check_model(operation.id, "request", operation.request_model, schema_index_map, report)
        _check_model(operation.id, "response", operation.response_model, schema_index_map, report)

    unregistered = sorted(
        operations(paths) - registered_routes,
        key=lambda item: (item[1], item[0]),
    )
    for method, path in unregistered:
        report.warnings.append(f"{method} {path} is in the snapshot but not registered yet")
    return report


def format_report(report: ContractReport, registry: OperationRegistry) -> str:
    """Render the report as the operator-facing coverage summary."""
    ids = {operation.id for operation in registry}
    execute_only = sorted(ids - report.typed)
    lines = ["dispatch-client OpenAPI contract check"]
    lines.append(
        f"registered operations: {report.registered}"
        f" (typed resource methods: {len(report.typed)};"
        f" execute()-only: {', '.join(execute_only) or 'none'})"
    )
    lines.extend(f"warning: {warning}" for warning in report.warnings)
    lines.extend(f"failure: {failure}" for failure in report.failures)
    lines.append(f"{len(report.failures)} failure(s), {len(report.warnings)} warning(s)")
    return "\n".join(lines)


def _check_model(
    operation_id: str,
    role: str,
    model: type | None,
    schema_index_map: Mapping[str, Mapping[str, Any]],
    report: ContractReport,
) -> None:
    if model is None:
        return
    name = getattr(model, "__name__", "")
    check_generated_model(
        report,
        operation_id=operation_id,
        role=role,
        model=model,
        schema={"$ref": f"#/components/schemas/{name}"},
        schema_index_map=schema_index_map,
        generated_module=_generated,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--openapi",
        type=Path,
        default=OPENAPI_PATH,
        help="OpenAPI snapshot to check (default: contracts/openapi-v1.json)",
    )
    args = parser.parse_args(argv)
    snapshot = json.loads(args.openapi.read_text(encoding="utf-8"))
    registry = default_registry()
    registry.validate()
    report = check_contract(registry, snapshot)
    print(format_report(report, registry))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
