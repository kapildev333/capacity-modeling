import csv
from itertools import product
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from labs.measure import classify
from labs.service import Gauge, Settings, make_app


def test_time_weighted_concurrency() -> None:
    gauge = Gauge()
    for delta, now in [(1, 0), (1, 1), (-1, 4), (-1, 5)]:
        gauge.change(delta, now)
    assert gauge.area / gauge.seconds == 1.6
    assert gauge.peak == 2 and gauge.active == 0


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def client_for(config: Settings) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=make_app(config)), base_url="http://test"
    )


@pytest.mark.anyio
async def test_stats_are_isolated() -> None:
    async with client_for(Settings(1, app_ms=1, db_ms=1, timeout_ms=1000)) as client:
        assert (await client.get("/stats")).status_code == 409
        assert (await client.get("/job")).json() == {"ok": True}
        stats = (await client.get("/stats")).json()
        assert stats["mean_active"] == 1
        assert 0 < stats["db_busy"] < stats["app_busy"] <= 1


@pytest.mark.anyio
async def test_timeout_releases_slots() -> None:
    async with client_for(Settings(1, timeout_ms=1, app_ms=100)) as client:
        assert (await client.get("/job")).status_code == 503
        assert (await client.get("/stats")).json()["db_busy"] == 0
    with pytest.raises(ValueError):
        Settings(0)


@pytest.mark.parametrize(
    ("change", "verdict"),
    [
        ({"sent": 101, "completed": 101}, "pass"),
        ({"sent": 102, "completed": 102}, "invalid"),
        ({"completed": 99}, "invalid"),
        ({"dropped": 1}, "invalid"),
        ({"p95_ms": 200.1}, "fail"),
        ({"error_fraction": 0.005}, "fail"),
    ],
)
def test_measurement_gate(change: dict[str, float], verdict: str) -> None:
    summary = {
        "sent": 100.0,
        "completed": 100.0,
        "dropped": 0.0,
        "p95_ms": 200.0,
        "error_fraction": 0.0,
    }
    assert classify({**summary, **change}, 100) == verdict


def test_recorded_curve() -> None:
    with (Path(__file__).parents[1] / "labs/curve.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 18
    assert {
        (int(r["trial"]), int(r["replicas"]), int(r["target_rps"])) for r in rows
    } == set(product([1, 2], [1, 2, 3], [15, 35, 60]))
    assert {r["verdict"] for r in rows} == {"pass", "fail"}
    for row in rows:
        metrics = {k: float(v) for k, v in row.items() if k != "verdict"}
        assert (
            classify(metrics, int(row["target_rps"]) * int(row["seconds"]))
            == row["verdict"]
        )
        assert 0 <= metrics["goodput_rps"] <= metrics["completed_rps"]


def test_custom_measurement_rates() -> None:
    import argparse

    from labs.measure import parse_rates

    assert parse_rates("1,10,100") == (1, 10, 100)
    for invalid in ("", "12,", "0", "101", "3,3", "2.5", "1,2,3,4,5,6,7,8,9,10,11"):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_rates(invalid)
