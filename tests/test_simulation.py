"""Independent calibration checks for the three offline experiments."""

import csv
import json
import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from capacity.simulation import simulate


def fixture(name: str) -> dict[str, Any]:
    return json.loads(Path(f"examples/extensions/{name}.json").read_text())


def test_erlang_c_analytic_values() -> None:
    case = fixture("queue")
    report = simulate(case)
    assert report["stable"] and report["utilization"] == 0.5
    assert report["probability_wait"] == pytest.approx(1 / 3)
    assert report["mean_response_ms"] == pytest.approx(400 / 3)
    assert report["probability_wait_over_target"] == pytest.approx(math.exp(-1) / 3)
    assert simulate({**case, "servers": 1, "arrival_rps": 8})[
        "mean_wait_ms"
    ] == pytest.approx(400)
    assert simulate({**case, "arrival_rps": 0})["mean_wait_ms"] == 0
    busy = simulate({**case, "servers": 10000, "arrival_rps": 99999})
    assert 0.99 < busy["probability_wait"] < 1


@pytest.mark.parametrize("arrival", [20, 21])
def test_no_stationary_mean_when_overloaded(arrival: int) -> None:
    p = simulate({**fixture("queue"), "arrival_rps": arrival})
    assert not p["stable"] and p["mean_wait_ms"] is None
    assert p["mean_response_ms"] is None and p["probability_wait"] is None


def test_queue_crosscheck_with_independent_events() -> None:
    q = {
        **fixture("events"),
        "requests": 15000,
        "warmup_requests": 500,
        "repetitions": 5,
        "arrival_rps": 10,
        "replicas": 2,
        "db_ms": 0,
        "app_ms": 100,
        "arrival_process": "poisson",
        "service_process": "exponential",
        "timeout_ms": 20000,
    }
    sim = simulate(q)
    assert sim["requests"] == 75000
    assert sim["timeouts"] == 0
    assert sim["mean_response_ms"] == pytest.approx(
        simulate(fixture("queue"))["mean_response_ms"], rel=0.05
    )


def test_simulation_matches_recorded_slo_verdicts() -> None:
    for trial in ("factorial", "control"):
        with Path(f"labs/{trial}.csv").open() as f:
            rows = list(csv.DictReader(f))
        assert rows
        for row in rows:
            sample = fixture("events")
            for field in ("replicas", "db_slots", "app_ms", "db_ms", "timeout_ms"):
                sample[field] = int(row[field])
            sample.update(requests=int(row["sent"]), arrival_rps=int(row["target_rps"]))
            out = simulate(sample)
            passes = out["p95_ms"] <= 200 and out["error_fraction"] < 0.005
            assert passes == (row["verdict"] == "pass")


def test_timeout_in_app_db_and_queues_does_not_leak_slots() -> None:
    case = {**fixture("events"), "requests": 100, "timeout_ms": 5}
    for replicas in (1, 10):
        for app in (1, 10):
            q = {**case, "arrival_rps": 5000, "app_ms": app, "replicas": replicas}
            assert simulate(q)["timeouts"] == 100
    assert simulate({**case, "app_ms": 3, "db_ms": 2})["timeouts"] == 0


def test_risk_reproducible_and_observed_baseline() -> None:
    case = fixture("risk")
    p = simulate(case)
    assert p == simulate(case)
    assert p["candidate_pods"] == 24
    assert p["p95_required_pods"] == 30
    assert p["observed_shortfall_fraction"] == 0.25
    assert p["probability_shortfall"] == pytest.approx(0.25, abs=0.02)
    # Both windows need 24 pods. Independent sampling of the two columns
    # would create an unobserved overloaded combination.
    case["observations"] = [
        {"peak_rps": 1200, "tested_rps_per_pod": 100},
        {"peak_rps": 600, "tested_rps_per_pod": 50},
    ]
    assert simulate(case)["probability_shortfall"] == 0


@pytest.mark.parametrize(
    ("name", "patch"),
    [
        ("events", {"requests": 100000, "repetitions": 3}),
        ("events", {"app_ms": float("inf")}),
        ("events", {"warmup_requests": -1}),
        ("risk", {"seed": False}),
        ("risk", {"observations": []}),
        ("queue", {"service_rps_per_server": 0}),
        ("queue", {"model": "queue.v2"}),
        ("queue", {"unknown": False}),
    ],
)
def test_reject_invalid_experiments(name: str, patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        simulate({**fixture(name), **patch})


@pytest.mark.parametrize(
    ("rps", "app", "db", "deadline", "requests"),
    [
        (10, 0.1, 0.2, 0.3, 1000),
        (700, 10, 20, 30, 360),
    ],
)
def test_completed_at_exact_deadline_including_fractional_arrivals(
    rps: int, app: float, db: float, deadline: float, requests: int
) -> None:
    q = {
        **fixture("events"),
        "arrival_rps": rps,
        "app_ms": app,
        "db_ms": db,
        "timeout_ms": deadline,
        "requests": requests,
        "replicas": 50,
        "db_slots": 50,
    }
    tied = simulate(q)
    assert tied["timeouts"] == 0
    assert tied["mean_response_ms"] == deadline
    assert tied["p99_ms"] == deadline
    # A real miss must never be hidden by an epsilon tolerance.
    earlier = math.nextafter(deadline, 0.0)
    late = simulate({**q, "timeout_ms": earlier})
    assert late["timeouts"] == requests
    assert late["p50_ms"] == late["p99_ms"] == earlier


def test_constant_arrivals_have_known_latency_ranks_and_warmup() -> None:
    # One arrival each millisecond, one completion every two milliseconds.
    # Latencies rise by 1 ms each. Discard 2,3,4 ms, retain 5 to 105 ms.
    q = {
        **fixture("events"),
        "requests": 101,
        "warmup_requests": 3,
        "replicas": 1,
        "db_ms": 0,
        "app_ms": 2,
        "arrival_rps": 1000,
    }
    report = simulate(q)
    assert report["requests"] == 101
    assert report["timeouts"] == 0
    assert report["mean_response_ms"] == 55
    assert report["p50_ms"] == 55
    assert report["p95_ms"] == 100
    assert report["p99_ms"] == 104
    assert report["offered_utilization"] == {"application": 2, "database": 0}
    assert len(report["warnings"]) == 1
    assert "application" in report["warnings"][0]


def test_deadline_censors_elapsed_latency_not_absolute_time() -> None:
    # Jobs finish at t=2 and t=4. Job 3 hits the deadline at t=5 before
    # finishing, so each remaining arrival also receives only 3 ms.
    q = {
        **fixture("events"),
        "requests": 5,
        "replicas": 1,
        "arrival_rps": 1000,
        "app_ms": 2,
        "db_ms": 0,
        "timeout_ms": 3,
    }
    report = simulate(q)
    assert report["timeouts"] == 3
    assert report["error_fraction"] == 0.6
    assert report["mean_response_ms"] == 2.8
    assert report["p50_ms"] == 3
    assert report["p99_ms"] == 3


def test_offered_utilization_warns_at_equality_independent_of_timeouts() -> None:
    q = fixture("events")
    below = simulate(q)
    assert below["offered_utilization"] == {"application": 0.9, "database": 0.9}
    assert below["warnings"] == []
    at = simulate({**q, "arrival_rps": 100})
    assert at["offered_utilization"] == {"application": 1, "database": 1}
    assert len(at["warnings"]) == 2
    assert at["timeouts"] == 0
    above = simulate({**q, "db_slots": 1})
    assert above["offered_utilization"] == {"application": 0.9, "database": 1.8}
    assert len(above["warnings"]) == 1
    assert "database" in above["warnings"][0]


def test_exact_fractional_spacing_at_capacity_through_slot_reuse() -> None:
    # 21 arrivals span 30 ms at 700/s, exactly when the first replica
    # becomes available again. The same equality holds for 14 DB slots.
    report = simulate(
        {
            **fixture("events"),
            "arrival_rps": 700,
            "app_ms": 10,
            "db_ms": 20,
            "replicas": 21,
            "db_slots": 14,
            "timeout_ms": 30,
            "requests": 360,
        }
    )
    assert report["timeouts"] == 0
    assert report["mean_response_ms"] == 30
    assert report["offered_utilization"] == {"application": 1, "database": 1}
