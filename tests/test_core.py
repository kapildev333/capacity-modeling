"""Examples, rounding boundaries, calibration scope and hard limits."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from capacity.core import HttpDetails, Plan, Scenario, WorkerDetails, plan

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
HTTP = json.loads((EXAMPLES / "http.json").read_text())
WORKER = json.loads((EXAMPLES / "worker.json").read_text())
DAY = date(2026, 5, 1)
MEASURED = {
    **HTTP,
    "evidence": "run-130",
    "profile": "v3-search-2cpu",
    "pod_slots_per_zone": 8,
    "db_pool_per_pod": 4,
    "db_connection_budget": 96,
    "measurement": {
        "model": "http.v1",
        "profile": "v3-search-2cpu",
        "measured_on": "2026-04-01",
        "expires_on": "2026-05-01",
        "max_rate_per_unit": 100,
        "max_total_units": 24,
        "zones_tested": 3,
        "zones_lost_tested": 1,
    },
}


@pytest.mark.parametrize("raw", [HTTP, WORKER, MEASURED])
def test_wire_round_trip(raw: dict[str, Any]) -> None:
    s = Scenario.model_validate(raw)
    assert Scenario.model_validate_json(s.model_dump_json()) == s
    result = plan(s, as_of=DAY)
    assert result == plan(raw, as_of=DAY)
    assert result.model_dump()["schema"] == "1.0"
    assert result.model_dump()["model"] == raw["model"]
    assert Plan.model_validate_json(result.model_dump_json()) == result
    assert Plan.model_validate(result.model_dump(mode="json")) == result
    assert plan(s.model_dump(mode="json"), as_of=DAY) == result


def test_http_example() -> None:
    p = plan(HTTP)
    assert p.status == "illustrative"
    assert p.total_units == 24
    assert p.unit == "pod"
    assert p.details == HttpDetails(
        peak_only_pods=15,
        reserve_pods=9,
        reserve_cost_usd=None,
        effective_rps=1200,
        usable_rps_per_pod=80,
        pods_per_zone=8,
        surviving_pods=16,
        surviving_capacity_rps=1280,
        db_required_qps=1200,
    )
    assert p.cost_usd is None
    assert p.trace and p.warnings
    assert p.constraints[0].state == "unknown"


@pytest.mark.parametrize(
    "patch,total,cost",
    [
        ({"zones_lost": 0}, 15, 438.0),
        ({"peak_rps": 1200}, 24, 700.8),
        ({"peak_rps": 1280}, 24, 700.8),
        ({"peak_rps": 1280.000001}, 27, 788.4),
        ({"tested_rps_per_pod": 80}, 30, 876.0),
        ({"peak_rps": 0}, 0, 0),
        ({"peak_rps": 1500, "hours": 10}, 30, 12.0),
    ],
)
def test_placement_and_pricing(patch: dict[str, Any], total: int, cost: float) -> None:
    p = plan({**HTTP, **patch, "unit_hour_usd": 0.04})
    assert (p.total_units, p.cost_usd) == (total, cost)


def test_retries_increase_db_load_but_skew_only_affects_zone_sizing() -> None:
    p = plan(
        {
            **HTTP,
            "retry_multiplier": 1.25,
            "skew_multiplier": 1.2,
            "queries_per_request": 2,
        }
    )
    assert isinstance(p.details, HttpDetails)
    assert p.total_units == 36
    assert p.details.effective_rps == 1500
    assert p.details.surviving_capacity_rps == 1600
    assert p.details.db_required_qps == 3000
    assert p.status == "infeasible"


def test_limits_take_priority_and_keep_required_count() -> None:
    for patch in ({"db_budget_qps": 1000}, {"pod_slots_per_zone": 7}):
        p = plan({**HTTP, **patch})
        assert p.status == "infeasible" and p.total_units == 24
        assert any(c.state == "fail" for c in p.constraints)
    assert plan({**MEASURED, "db_budget_qps": 0}, as_of=DAY).status == "infeasible"
    assert plan({**WORKER, "worker_slots": 7}).status == "infeasible"


def test_integer_rounding_uses_exact_decimal_ratios() -> None:
    p = plan(
        {
            **WORKER,
            "backlog_jobs": 0,
            "arrival_jobs_s": 2.1,
            "usable_jobs_s_per_worker": 0.3,
        }
    )
    assert p.total_units == 7
    p = plan(
        {
            **HTTP,
            "zones": 1,
            "zones_lost": 0,
            "peak_rps": 2.1,
            "tested_rps_per_pod": 3,
            "usable_fraction": 0.1,
        }
    )
    assert p.total_units == 7


@pytest.mark.parametrize(
    "incoming,backlog,total,seconds",
    [
        (60, 6000, 8, 300),
        (60, 6001, 9, 6001 / 30),
        (0, 0, 0, 0),
        (0, 1, 1, 0.1),
        (60, 0, 6, 0),
        (60.1, 0, 7, 0),
    ],
)
def test_worker_drain(
    incoming: float, backlog: int, total: int, seconds: float
) -> None:
    p = plan({**WORKER, "arrival_jobs_s": incoming, "backlog_jobs": backlog})
    assert p.status == "illustrative"
    assert p.total_units == total
    assert p.unit == "worker"
    assert isinstance(p.details, WorkerDetails)
    assert p.details.drain_seconds == pytest.approx(seconds)
    assert p.details.drain_seconds <= WORKER["drain_seconds"]


def test_attested_scope_and_utc_expiry() -> None:
    for day in [date(2026, 4, 1), DAY]:
        assert plan(MEASURED, as_of=day).status == "feasible"
    for day in [date(2026, 3, 31), date(2026, 5, 2)]:
        assert plan(MEASURED, as_of=day).status == "unverified"
    assert (
        plan(
            {**MEASURED, "db_budget_qps": None, "queries_per_request": 0}, as_of=DAY
        ).status
        == "feasible"
    )
    assert (
        plan(
            {
                "schema": "1.0",
                **WORKER,
                "evidence": "workers-1",
                "profile": "model-31",
                "worker_slots": 8,
                "measurement": {
                    "model": "worker.v1",
                    "profile": "model-31",
                    "measured_on": "2026-04-01",
                    "expires_on": "2026-05-01",
                    "max_rate_per_unit": 10,
                    "max_total_units": 8,
                },
            },
            as_of=DAY,
        ).status
        == "feasible"
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"evidence": None},
        {"measurement": None},
        {"db_budget_qps": None},
        {"pod_slots_per_zone": None},
        {"profile": "new-build"},
    ],
)
def test_unknowns_are_not_feasible(patch: dict[str, Any]) -> None:
    p = plan({**MEASURED, **patch}, as_of=DAY)
    assert p.status == "unverified" and p.warnings


@pytest.mark.parametrize(
    "patch",
    [
        {"model": "worker.v1"},
        {"zones_tested": 4},
        {"zones_lost_tested": 0},
        {"max_rate_per_unit": 99},
        {"max_total_units": 23},
    ],
)
def test_outside_envelope(patch: dict[str, Any]) -> None:
    p = plan(
        {**MEASURED, "measurement": {**MEASURED["measurement"], **patch}}, as_of=DAY
    )
    assert p.status == "unverified" and p.warnings


@pytest.mark.parametrize(
    "patch",
    [
        {"schema": "2.0"},
        {"model": "other"},
        {"units": "pod"},
        {"zones": False},
        {"zones_lost": 3},
        {"zones": 2.0},
        {"skew_multiplier": 3},
        {"retry_multiplier": 0.9},
        {"peak_rps": True},
        {"peak_rps": "10"},
        {"peak_rps": -1},
        {"peak_rps": float("inf")},
        {"peak_rps": 1e200},
        {"tested_rps_per_pod": 0},
        {"tested_rps_per_pod": float("nan")},
        {"usable_fraction": 0},
        {"usable_fraction": 80},
        {"unit_hour_usd": -1},
        {"evidence": "bad\nname"},
        {"measurement": {**MEASURED["measurement"], "expires_on": "2026-03-31"}},
        {"measurement": {**MEASURED["measurement"], "expires_on": "2026-02-30"}},
        {"measurement": {**MEASURED["measurement"], "measured_on": 0}},
        {"measurement": {**MEASURED["measurement"], "zones_lost_tested": 3}},
    ],
)
def test_reject_bad_input(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        plan({**HTTP, **patch})


@pytest.mark.parametrize(
    "patch",
    [
        {"backlog_jobs": 0.5},
        {"arrival_jobs_s": -1},
        {"usable_jobs_s_per_worker": 0},
        {"drain_seconds": 0},
    ],
)
def test_worker_reject_bad_input(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        plan({**WORKER, **patch})


def test_extreme_sizing_remains_safe_for_json_consumers() -> None:
    for scenario in [
        {
            **HTTP,
            "peak_rps": 1e9,
            "zones": 32,
            "zones_lost": 31,
            "retry_multiplier": 10,
            "tested_rps_per_pod": 0.01,
            "usable_fraction": 0.01,
        },
        {
            **WORKER,
            "arrival_jobs_s": 1e9,
            "backlog_jobs": 10**9,
            "drain_seconds": 0.001,
            "usable_jobs_s_per_worker": 0.001,
        },
    ]:
        result = plan(scenario)
        assert result.total_units < 2**53
        json.dumps(result.model_dump(mode="json"), allow_nan=False)


def test_synthetic_id_stays_illustrative_with_measured_fields():
    assert (
        plan(MEASURED | {"evidence": "Synthetic-test"}, as_of=DAY).status
        == "illustrative"
    )


def test_database_pool_and_price_of_reserve():
    result = plan({**MEASURED, "unit_hour_usd": 0.04}, as_of=DAY)
    assert isinstance(result.details, HttpDetails)
    assert result.details.reserve_cost_usd == 262.8
    assert result.status == "feasible"
    assert (
        plan({**MEASURED, "db_connection_budget": 95}, as_of=DAY).status == "infeasible"
    )
    assert (
        plan({**MEASURED, "db_connection_budget": None}, as_of=DAY).status
        == "unverified"
    )
    assert (
        plan(
            {**MEASURED, "db_pool_per_pod": None, "db_connection_budget": None},
            as_of=DAY,
        ).status
        == "unverified"
    )
    with pytest.raises(ValidationError):
        plan({**MEASURED, "db_pool_per_pod": None}, as_of=DAY)


def test_hot_zone_exceeds_reserve():
    assert plan({**HTTP, "skew_multiplier": 1.1}).total_units == 27


def test_advisory_scope_warnings():
    p = plan({**MEASURED, "zones_lost": 0, "peak_rps": 0}, as_of=DAY)
    assert p.status == "feasible"
    assert all(
        any(word in w for w in p.warnings)
        for word in ("Pilot", "Zero demand", "No zone")
    )
    p = plan(
        {**MEASURED, "peak_rps": 400, "skew_multiplier": 1.9, "retry_multiplier": 1.3},
        as_of=DAY,
    )
    assert any("tested ranges" in w for w in p.warnings)


def test_equal_placement_minimality_by_enumeration():
    for zones in range(2, 7):
        for lost in range(zones):
            for rps in (0, 1, 79, 80, 81, 159, 160, 161, 1200, 1281):
                p = plan(HTTP | {"zones": zones, "zones_lost": lost, "peak_rps": rps})
                # Search the candidate layouts without using the sizing formula.
                first = next(n for n in range(20) if (zones - lost) * n * 80 >= rps)
                assert p.total_units == first * zones
