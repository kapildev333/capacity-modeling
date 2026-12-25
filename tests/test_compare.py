"""Compare the same HTTP service under several simultaneous constraints."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from capacity.compare import compare
from capacity.core import plan


def matrix() -> dict[str, Any]:
    return json.loads(Path("examples/extensions/compare.json").read_text())


def test_matrix_matches_independent_plans() -> None:
    raw = matrix()
    report = compare(raw)
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    assert raw == matrix()
    assert report["baseline"] == "peak"
    rows = report["rows"]
    assert [r["warm_pods"] for r in rows] == [15, 24, 27, 30, 24, 30]
    assert rows[1]["delta_cost_usd"] == 262.80
    assert rows[4]["warm_status"] == "infeasible"
    for case, row in zip(raw["cases"], rows, strict=True):
        p = plan(case["scenario"])
        assert row["warm_pods"] == p.total_units
        assert row["delta_pods"] == p.total_units - 15
        assert row["warm_status"] == p.status
        assert row["cost_usd"] == p.cost_usd
    assert rows[-1]["rollout"] == {
        "surge_per_zone": 1,
        "total_pods": 33,
        "slots_per_zone": {"required": 11, "available": 10, "state": "fail"},
        "db_connections": {"required": 132, "available": 120, "state": "fail"},
    }


def test_overlap_checks_are_independent() -> None:
    raw = matrix()
    s = raw["cases"][-1]["scenario"]
    s["pod_slots_per_zone"] = 11
    overlap = compare(raw)["rows"][-1]["rollout"]
    assert overlap["slots_per_zone"]["state"] == "pass"
    assert overlap["db_connections"]["state"] == "fail"
    del s["db_connection_budget"], s["db_pool_per_pod"], s["pod_slots_per_zone"]
    del raw["cases"][0]["scenario"]["unit_hour_usd"]
    row = compare(raw)["rows"][-1]
    assert row["rollout"]["slots_per_zone"]["state"] == "unknown"
    assert row["rollout"]["db_connections"]["state"] == "unknown"
    assert row["delta_cost_usd"] is None


@pytest.mark.parametrize(
    "change",
    [{"profile": None}, {"profile": "other"}, {"hours": 5}, {"model": "worker.v1"}],
)
def test_reject_different_workloads_and_horizons(change: dict[str, Any]) -> None:
    raw = matrix()
    raw["cases"][1]["scenario"].update(change)
    with pytest.raises(ValidationError):
        compare(raw)


@pytest.mark.parametrize("value", [0.5, True, -1])
def test_surge_is_a_whole_count(value: Any) -> None:
    raw = matrix()
    raw["cases"][1]["surge_per_zone"] = value
    with pytest.raises(ValidationError):
        compare(raw)


def test_name_and_size_limits() -> None:
    one = matrix()["cases"][0]
    for count in (1, 2, 33):
        with pytest.raises(ValidationError):
            compare({"schema": "1.0", "cases": [one] * count})


def test_replay_applies_the_same_date_to_every_case(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    from capacity.cli import main

    raw = matrix()
    for case in raw["cases"]:
        case["scenario"].update(
            evidence="loadtest-01",
            measurement={
                "model": "http.v1",
                "profile": "checkout-v1",
                "measured_on": "2026-04-01",
                "expires_on": "2026-04-30",
                "max_rate_per_unit": 100,
                "max_total_units": 30,
                "zones_tested": 3,
                "zones_lost_tested": 1,
            },
        )
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(raw))
    for day in [date(2026, 4, 30), date(2026, 5, 1)]:
        report = compare(raw, as_of=day)
        assert report["evaluated_on"] == day.isoformat()
        assert main(["compare", str(path), "--as-of", day.isoformat()]) == 0
        assert json.loads(capsys.readouterr().out) == report
        for case, row in zip(raw["cases"], report["rows"], strict=True):
            assert row["warm_status"] == plan(case["scenario"], as_of=day).status
        rollout = report["rows"][-1]
        assert rollout["warm_status"] == (
            "feasible" if day.month == 4 else "unverified"
        )
        assert len(rollout["rollout_warnings"]) == 2


def test_large_surge_checks_each_budget_without_changing_warm_plan():
    raw = matrix()
    case = raw["cases"][-1]
    case["surge_per_zone"] = 3
    row = compare(raw)["rows"][-1]
    assert row["warm_pods"] == 30
    assert row["warnings"] == plan(case["scenario"]).warnings
    assert row["rollout"]["total_pods"] == 39
    assert row["rollout"]["slots_per_zone"]["required"] == 13
    assert row["rollout"]["db_connections"]["required"] == 156
    assert "13 slots" in row["rollout_warnings"][0]
    assert "156 database connections" in row["rollout_warnings"][1]
    case["scenario"].update(pod_slots_per_zone=13, db_connection_budget=156)
    assert compare(raw)["rows"][-1]["rollout_warnings"] == []
    del case["scenario"]["db_connection_budget"], case["scenario"]["pod_slots_per_zone"]
    warnings = compare(raw)["rows"][-1]["rollout_warnings"]
    assert len(warnings) == 2 and all("Missing" in w for w in warnings)
    case["surge_per_zone"] = 0
    assert compare(raw)["rows"][-1]["rollout_warnings"] == []
