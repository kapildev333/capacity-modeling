"""Portable starter projects and a synthetic compatibility check."""

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .batch import BatchResult, Manifest, batch
from .core import Plan, Scenario, plan

KIT = Path(__file__).with_name("kit")
# Explicit copy list. Do not export local development files or arbitrary user data.
STARTER_FILES = (
    "README.md",
    "compose.yaml",
    "openapi.json",
    "project.json",
    "node/client.mjs",
    "node/client.d.mts",
    "node/plan.mjs",
    "node/README.md",
    "node/client.test.mjs",
    "go/go.mod",
    "go/client.go",
    "go/plan.go",
    "go/cmd/plan/main.go",
    "go/README.md",
    "go/client_test.go",
    "go/cmd/plan/main_test.go",
    "dotnet/Plan.csproj",
    "dotnet/Program.cs",
    "dotnet/README.md",
    "java/Plan.java",
    "java/README.md",
)


def schema(kind: str) -> dict[str, Any]:
    if kind == "openapi":
        return json.loads((KIT / "openapi.json").read_bytes())
    contracts: dict[str, type[BaseModel]] = {
        "plan": Plan,
        "scenario": Scenario,
        "manifest": Manifest,
        "batch": BatchResult,
    }
    return contracts[kind].model_json_schema(
        mode="serialization" if kind in ("plan", "batch") else "validation"
    )


def examples() -> dict[str, Any]:
    raw = json.loads((KIT / "project.json").read_bytes())
    return {entry["scenario"]["model"]: entry["scenario"] for entry in raw["workloads"]}


def init(directory: Path) -> dict[str, Any]:
    try:
        destination = directory.resolve(strict=False)
    except RuntimeError as exc:
        # Python 3.12 raises RuntimeError for symlink loops.
        raise ValueError("Cannot resolve the starter destination") from exc
    if destination.is_relative_to(KIT.resolve().parent):
        raise ValueError("Choose a project folder outside the installed planner")
    files = {name: (KIT / name).read_bytes() for name in STARTER_FILES}
    samples = examples()
    for name, value in [
        (f"schemas/{key}", schema(key))
        for key in ("scenario", "plan", "manifest", "batch")
    ] + [("http", samples["http.v1"]), ("worker", samples["worker.v1"])]:
        files[name + ".json"] = (json.dumps(value, indent=2) + "\n").encode()
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise ValueError("Destination exists. Choose a new folder.") from exc
    for name, body in files.items():
        target = directory / name
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as fp:
            fp.write(body)
    return {
        "created": sorted(files),
        "try": "Run capacity batch project.json from the new directory.",
    }


def doctor(remote: bool = False) -> dict[str, Any]:
    """Never read workload data from the current directory or user configuration."""
    from .client import Client

    samples = examples()
    scenarios = [
        samples["http.v1"],
        samples["worker.v1"],
        {**samples["http.v1"], "db_budget_qps": 1000},
    ]
    expected = [plan(s) for s in scenarios]
    project = json.loads((KIT / "project.json").read_bytes())
    report = batch(project)
    if (
        [(p.status, p.total_units) for p in expected]
        != [("illustrative", 24), ("illustrative", 8), ("infeasible", 24)]
        or report["all_feasible"]
        or report["total_units"] != {"pod": 24, "worker": 8}
        or not all((KIT / name).is_file() for name in STARTER_FILES)
    ):
        raise ValueError("Installed planner failed local fixture checks")
    if remote:
        if not os.environ.get("CAPACITY_URL"):
            raise ValueError("Set CAPACITY_URL explicitly for remote diagnostics")
        with Client.from_env() as client:
            for scenario, reference in zip(scenarios, expected, strict=True):
                if client.plan(scenario) != reference:
                    raise ValueError("Service disagrees with the installed planner")
            if client.batch(project).model_dump(mode="json", by_alias=True) != report:
                raise ValueError("Service disagrees with the installed batch planner")
    return {
        "ok": True,
        "remote_checked": remote,
        "schema": "1.0",
        "checks": [
            "web service",
            "worker queue",
            "database shortfall",
            "mixed batch",
            "starter files",
        ],
        "scope": "Synthetic examples only. Workload suitability and deployment readiness remain untested.",
    }
