"""Compare the same HTTP service under several simultaneous constraints."""

import json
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
