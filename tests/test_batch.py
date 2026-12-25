"""Batch planning preserves complete per-workload decisions."""

import json
from copy import deepcopy
from datetime import date
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from capacity.batch import BatchResult, Manifest, batch
from capacity.cli import main
from capacity.core import plan


@pytest.fixture
def project() -> dict[str, Any]:
    return {
        "schema": "1.0",
        "workloads": [
            {
                "name": "checkout",
                "scenario": json.loads(Path("examples/http.json").read_text()),
            },
            {
                "name": "queue",
                "scenario": json.loads(Path("examples/worker.json").read_text()),
            },
        ],
    }


def test_round_trip_in_order(project: dict[str, Any]):
    before = deepcopy(project)
    draft = Manifest.model_validate(project)
    result = batch(draft)
    assert result == batch(project) == json.loads(json.dumps(result, allow_nan=False))
    Draft202012Validator(Manifest.model_json_schema()).validate(project)
    Draft202012Validator(BatchResult.model_json_schema(mode="serialization")).validate(
        result
    )
    assert project == before
    assert result["workloads"] == [
        {
            "name": entry["name"],
            "plan": plan(entry["scenario"]).model_dump(mode="json", by_alias=True),
        }
        for entry in project["workloads"]
    ]
    assert result["status_counts"] == {
        "illustrative": 2,
        "unverified": 0,
        "feasible": 0,
        "infeasible": 0,
    }
    assert result["total_units"] == {"pod": 24, "worker": 8}
    assert not result["all_feasible"]
    assert result["total_cost_usd"] is None
    assert result["evaluated_on"] is None


def test_batch_statuses_are_independent(project: dict[str, Any]):
    project["workloads"][0]["scenario"]["db_budget_qps"] = 500
    del project["workloads"][1]["scenario"]["evidence"]
    result = batch(project)
    assert result["status_counts"] == {
        "illustrative": 0,
        "unverified": 1,
        "feasible": 0,
        "infeasible": 1,
    }
    assert result["total_units"]["pod"] == 24
    assert not result["all_feasible"]


def test_free_and_unknown_costs_and_mixed_periods(project: dict[str, Any]):
    http, worker = (x["scenario"] for x in project["workloads"])
    http["unit_hour_usd"] = 0.04
    missing = "Missing unit prices. No partial cost total is reported."
    periods = "Cost periods differ. Compare individual workload costs separately."
    partial = batch(project)
    assert partial["total_cost_usd"] is None
    assert missing in partial["warnings"] and periods not in partial["warnings"]
    worker["unit_hour_usd"] = 0
    free = batch(project)
    assert free["total_cost_usd"] == 700.8
    assert missing not in free["warnings"] and periods not in free["warnings"]
    worker["unit_hour_usd"] = 0.01
    assert batch(project)["total_cost_usd"] == 759.2
    worker["hours"] = 24
    result = batch(project)
    assert result["hours"] is None and result["total_cost_usd"] is None
    assert result["workloads"][1]["plan"]["cost_usd"] == 1.92
    assert periods in result["warnings"] and missing not in result["warnings"]
    del http["unit_hour_usd"]
    assert {periods, missing}.issubset(batch(project)["warnings"])


@pytest.fixture
def measured(project: dict[str, Any]) -> dict[str, Any]:
    for row in project["workloads"]:
        s = row["scenario"]
        s.update(
            evidence="test-01",
            profile="demo",
            measurement={
                "model": s["model"],
                "profile": "demo",
                "measured_on": "2026-03-01",
                "expires_on": "2026-03-30",
                "max_rate_per_unit": 100,
                "max_total_units": 24,
            },
        )
        if s["model"] == "http.v1":
            s.update(pod_slots_per_zone=8, db_pool_per_pod=1, db_connection_budget=24)
            s["measurement"].update(zones_tested=3, zones_lost_tested=1)
        else:
            s["worker_slots"] = 8
    return project


def test_as_of_valid_and_expired(measured: dict[str, Any]):
    then = batch(measured, as_of=date(2026, 3, 30))
    assert then["all_feasible"]
    assert then["evaluated_on"] == "2026-03-30"
    assert all(
        row["plan"]["evaluated_on"] == then["evaluated_on"] for row in then["workloads"]
    )
    assert BatchResult.model_validate(then).model_dump(mode="json") == then
    assert any("Shared" in note for note in then["warnings"])
    expired = batch(measured, as_of=date(2026, 3, 31))
    assert not expired["all_feasible"] and expired["status_counts"]["unverified"] == 2
    with pytest.raises(TypeError):
        invalid: Any = "2026-03-31"
        batch(measured, as_of=invalid)


@pytest.mark.parametrize(
    "bad",
    ["duplicate", "type", "name", "extra", "model", "schema", "empty", "overlimit"],
)
def test_invalid_manifest_fails_before_planning(
    project: dict[str, Any], bad: str, monkeypatch: pytest.MonkeyPatch
):
    rows = project["workloads"]
    if bad == "duplicate":
        rows[1]["name"] = rows[0]["name"]
    elif bad == "type":
        rows[1]["scenario"]["backlog_jobs"] = "1"
    elif bad == "name":
        rows[1]["name"] = ""
    elif bad == "extra":
        rows[1]["override"] = 1
    elif bad == "model":
        rows[1]["scenario"]["model"] = "custom.v1"
    elif bad == "schema":
        project["schema"] = 1
    elif bad == "empty":
        rows.clear()
    elif bad == "overlimit":
        project["workloads"] = [{**rows[0], "name": str(i)} for i in range(101)]

    def unexpected(*args: Any, **kwargs: Any) -> None:
        pytest.fail("planned partial manifest")

    monkeypatch.setattr(import_module("capacity.batch"), "plan", unexpected)
    with pytest.raises(ValidationError):
        batch(project)


def test_count_limits_and_exact_large_integer_totals(project: dict[str, Any]):
    rows = project["workloads"]
    rows.pop()
    assert batch(project)["total_units"] == {"pod": 24, "worker": 0}
    rows[0]["scenario"].update(
        peak_rps=1e9,
        retry_multiplier=10,
        zones=32,
        zones_lost=31,
        tested_rps_per_pod=0.01,
        usable_fraction=0.01,
    )
    project["workloads"] = [{**rows[0], "name": str(i)} for i in range(100)]
    result = batch(project)
    assert result["total_units"]["pod"] == 320_000_000_000_000_000
    assert any("lossless" in note for note in result["warnings"])


def test_sdk_example_and_manifest_revalidation():
    import capacity

    sample = json.loads(Path("examples/project.json").read_text())
    manifest = capacity.Manifest.model_validate(sample)
    report = capacity.batch(manifest)
    assert report == batch(sample)
    assert report["total_units"] == {"pod": 24, "worker": 8}
    assert report["status_counts"]["illustrative"] == 2
    manifest.workloads.append(manifest.workloads[0])
    with pytest.raises(ValidationError, match="unique"):
        capacity.batch(manifest)


STATUSES = ("feasible", "unverified", "illustrative", "infeasible")
REPLAY = date(2026, 3, 30)


def set_status(scenario: dict[str, Any], status: str) -> None:
    """Change inputs to exercise the real status rules, including priority."""
    if status == "infeasible":
        key = "pod_slots_per_zone" if scenario["model"] == "http.v1" else "worker_slots"
        scenario[key] = 0
    elif status == "illustrative":
        scenario["evidence"] = "synthetic-example"
    elif status == "unverified":
        del scenario["measurement"]


@pytest.mark.parametrize("checkout", STATUSES)
@pytest.mark.parametrize("queue", STATUSES)
def test_batch_cli_status_pairs(
    measured: dict[str, Any],
    checkout: str,
    queue: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    expected = [checkout, queue]
    for row, status in zip(measured["workloads"], expected, strict=True):
        set_status(row["scenario"], status)
    report = batch(measured, as_of=REPLAY)
    assert [entry["plan"]["status"] for entry in report["workloads"]] == expected
    assert report["status_counts"] == {
        status: expected.count(status) for status in STATUSES
    }
    both_feasible = checkout == queue == "feasible"
    assert report["all_feasible"] is both_feasible

    path = tmp_path / "batch.json"
    path.write_text(json.dumps(measured))
    args = ["batch", str(path), "--as-of", REPLAY.isoformat()]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert main([*args, "--require-feasible"]) == (0 if both_feasible else 3)
    assert json.loads(capsys.readouterr().out) == report


@pytest.mark.parametrize("status", STATUSES)
def test_single_plan_require_feasible(
    measured: dict[str, Any],
    status: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    scenario = measured["workloads"][0]["scenario"]
    set_status(scenario, status)
    path = tmp_path / "checkout.json"
    path.write_text(json.dumps(scenario))
    args = ["plan", str(path), "--as-of", REPLAY.isoformat(), "--require-feasible"]
    assert main(args) == (0 if status == "feasible" else 3)
    assert json.loads(capsys.readouterr().out)["status"] == status
