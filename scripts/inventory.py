"""Produce a local CycloneDX inventory of this checkout's runtime with the API extra."""

import json
import sys
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Any

from packaging.licenses import InvalidLicenseExpression, canonicalize_license_expression
from packaging.markers import Marker
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = "service-capacity-kit"


def _license(value: str | None) -> str | None:
    # Never serialize raw metadata, arbitrary LicenseRef text or license bodies.
    if not value or len(value) > 256 or "licenseref" in value.lower():
        return None
    try:
        return canonicalize_license_expression(value)
    except InvalidLicenseExpression:
        return None


def inventory(lock: Path) -> dict[str, Any]:
    records = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    components = []
    graph = []
    visited: dict[str, str] = {}

    def visit(edge: dict[str, Any]) -> str:
        name = canonicalize_name(edge["name"], validate=True)
        if edge.get("extra") or edge.get("extras"):
            raise ValueError("nested extras require review")
        candidates = [
            row
            for row in records
            if row["name"] == name
            and ("version" not in edge or row["version"] == edge["version"])
        ]
        if len(candidates) != 1:
            raise ValueError("missing or ambiguous lock entry")
        row = candidates[0]
        version = Version(row["version"])
        if version.local or version.epoch:
            raise ValueError("non-public version")
        reference = f"pkg:pypi/{name}@{version}"
        if name in visited:
            if visited[name] != reference:
                raise ValueError("conflicting versions")
            return reference
        visited[name] = reference
        deps = row.get("dependencies", [])
        if name == ROOT:
            deps = deps + row["optional-dependencies"]["api"]
        else:
            if row["source"] != {"registry": "https://pypi.org/simple"}:
                raise ValueError("review non-public source")
            installed = distribution(name)
            if Version(installed.version) != version:
                raise ValueError("installed dependency differs from lock")
            data = installed.metadata
            expression = _license(data.get("License-Expression") or data.get("License"))
            component: dict[str, Any] = {
                "type": "library",
                "name": name,
                "version": str(version),
                "bom-ref": reference,
                "purl": reference,
                "scope": "required",
            }
            if expression:
                component["licenses"] = [{"expression": expression}]
            else:
                component["properties"] = [
                    {"name": "capacity:license-review", "value": "required"}
                ]
            components.append(component)
        refs = {
            visit(dep)
            for dep in deps
            if "marker" not in dep or Marker(dep["marker"]).evaluate()
        }
        graph.append({"ref": reference, "dependsOn": sorted(refs)})
        return reference

    root = visit({"name": ROOT})
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": ROOT,
                "version": root.split("@")[1],
                "bom-ref": root,
            }
        },
        "components": sorted(components, key=lambda c: c["name"]),
        "dependencies": sorted(graph, key=lambda e: e["ref"]),
    }


def main() -> int:
    try:
        result = inventory(Path(__file__).resolve().parents[1] / "uv.lock")
    except (OSError, KeyError, TypeError, ValueError, PackageNotFoundError):
        print(
            "Inventory failed. Check the lock and run uv sync --locked --extra api.",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
