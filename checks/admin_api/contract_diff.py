"""Compare Stage 9 archive contract with the working admin API contract."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

import yaml

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}


def operations(schema):
    return {
        (method, path): operation
        for path, methods in schema["paths"].items()
        for method, operation in methods.items()
        if method in HTTP_METHODS
    }


def compare(before, after):
    existing = operations(before)
    current = operations(after)
    missing = sorted(existing.keys() - current.keys())
    added = sorted(current.keys() - existing.keys())
    common = sorted(existing.keys() & current.keys())
    changed = sorted(key for key in common if existing[key] != current[key])
    renamed = [key for key in common if existing[key]["operationId"] != current[key]["operationId"]]
    old_schemas = before["components"]["schemas"]
    new_schemas = after["components"]["schemas"]
    lost_schemas = sorted(old_schemas.keys() - new_schemas.keys())
    removed_enum_values = {
        name: sorted(lost)
        for name, schema in old_schemas.items()
        if "enum" in schema and name in new_schemas
        if (lost := set(schema["enum"]) - set(new_schemas[name].get("enum", ())))
    }
    ids = {operation["operationId"] for operation in current.values()}
    return {
        "versions": [before["info"]["version"], after["info"]["version"]],
        "operation_counts": [len(existing), len(current)],
        "path_counts": [len(before["paths"]), len(after["paths"])],
        "schema_counts": [len(old_schemas), len(new_schemas)],
        "unchanged_operation_definitions": len(common) - len(changed),
        "missing_operations": missing,
        "renamed_operations": renamed,
        "duplicate_ids": len(current) - len(ids),
        "lost_schema_names": lost_schemas,
        "removed_enum_values": removed_enum_values,
        "changed_operation_definitions": [
            [method, path, existing[method, path]["operationId"]] for method, path in changed
        ],
        "added_operations": [
            [method, path, current[method, path]["operationId"]] for method, path in added
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage9_archive", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    with ZipFile(args.stage9_archive) as archive:
        before = yaml.safe_load(archive.read("contracts/openapi.yaml"))
    after = yaml.safe_load(args.candidate.read_text())
    result = compare(before, after)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(
        any(
            result[key]
            for key in (
                "missing_operations",
                "renamed_operations",
                "duplicate_ids",
                "removed_enum_values",
            )
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
