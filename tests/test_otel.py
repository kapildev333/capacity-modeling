"""OTLP profile and aggregation checks using only local files."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from capacity.otel import read_otel
from capacity.telemetry import read_snapshot

EXAMPLE = Path("examples/evidence/otel.json")


@pytest.fixture
def batch() -> dict[str, Any]:
    return json.loads(EXAMPLE.read_text())


def metric(batch: dict[str, Any]) -> dict[str, Any]:
    return batch["resourceMetrics"][0]["scopeMetrics"][0]["metrics"][0]


def save(tmp_path: Path, batch: dict[str, Any]) -> Path:
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(batch))
    return path


def test_offline_prometheus_equivalence():
    report = read_otel(EXAMPLE)
    assert report["window_seconds"] == 300
    assert report["service"] == "checkout"
    assert read_snapshot(EXAMPLE.with_name("prometheus.json")) == {
        **{key: value for key, value in report.items() if key != "service"},
        "window_seconds": None,
    }


def test_multi_service_requires_explicit_selection(
    tmp_path: Path, batch: dict[str, Any]
):
    copy = deepcopy(batch["resourceMetrics"][0])
    copy["resource"]["attributes"][0]["value"]["stringValue"] = "other"
    batch["resourceMetrics"].append(copy)
    path = save(tmp_path, batch)
    with pytest.raises(ValueError, match="select a single service"):
        read_otel(path)
    assert read_otel(path, service="checkout") == read_otel(EXAMPLE)
    with pytest.raises(ValueError, match="no duration"):
        read_otel(path, service="missing")


def test_multiple_replicas_and_unrelated_metrics(tmp_path: Path, batch: dict[str, Any]):
    copy = deepcopy(batch["resourceMetrics"][0])
    copy["resource"]["attributes"].append(
        {"key": "service.instance.id", "value": {"stringValue": "replica-2"}}
    )
    copy["scopeMetrics"][0]["metrics"].append({"name": "other", "gauge": {}})
    batch["resourceMetrics"].append(copy)
    assert read_otel(save(tmp_path, batch))["throughput_rps"] == 2400


@pytest.mark.parametrize(
    "problem",
    [
        "missing-name",
        "unit",
        "temporality",
        "missing-status",
        "status-range",
        "unavailable",
        "skew",
        "duplicated-attr",
        "duplicated-stream",
        "total",
        "boolean",
        "bounds",
        "reversed",
    ],
)
def test_incompatible_histogram_rejected(
    tmp_path: Path, batch: dict[str, Any], problem: str
):
    m = metric(batch)
    hist = m["histogram"]
    points = hist["dataPoints"]
    point = points[0]
    if problem == "missing-name":
        batch["resourceMetrics"][0]["resource"]["attributes"].clear()
    elif problem == "unit":
        m["unit"] = "ms"
    elif problem == "temporality":
        hist["aggregationTemporality"] = 2
    elif problem == "missing-status":
        point["attributes"] = []
    elif problem == "status-range":
        point["attributes"][0]["value"] = {"intValue": "601"}
    elif problem == "unavailable":
        point["flags"] = 1
    elif problem == "skew":
        point["startTimeUnixNano"] = int(point["startTimeUnixNano"]) - 1
    elif problem == "duplicated-attr":
        point["attributes"] *= 2
    elif problem == "duplicated-stream":
        points.append(point)
    elif problem == "total":
        point["count"] = 1
    elif problem == "boolean":
        point["count"] = True
    elif problem == "bounds":
        point["explicitBounds"][0] = 0.01
    elif problem == "reversed":
        for row in points:
            row["explicitBounds"].reverse()
    with pytest.raises(ValueError):
        read_otel(save(tmp_path, batch))


def test_cli_otel_service_scope(capsys: pytest.CaptureFixture[str]):
    from capacity.cli import main

    options = ["telemetry", "--otel", str(EXAMPLE)]
    assert main([*options, "--service", "checkout"]) == 0
    assert json.loads(capsys.readouterr().out) == read_otel(EXAMPLE)
    assert main([*options, "--job", "checkout"]) == 2
    assert "--job" in capsys.readouterr().err
    assert main(["telemetry", "--snapshot", str(EXAMPLE), "--service", "checkout"]) == 2
    assert "--service" in capsys.readouterr().err


def test_elapsed_time_drives_rate(tmp_path: Path, batch: dict[str, Any]):
    for point in metric(batch)["histogram"]["dataPoints"]:
        point["startTimeUnixNano"] = str(int(point["timeUnixNano"]) - 90_000_000_000)
    report = read_otel(save(tmp_path, batch))
    assert report["window_seconds"] == 90
    assert report["throughput_rps"] == 4000
    assert report["error_fraction"] == 0.0025
    assert report["p95_ms"] == 150


@pytest.mark.parametrize("temporality", [0, 3, "1"])
def test_unknown_temporality_rejected(
    tmp_path: Path, batch: dict[str, Any], temporality: Any
):
    metric(batch)["histogram"]["aggregationTemporality"] = temporality
    with pytest.raises(ValueError):
        read_otel(save(tmp_path, batch))


@pytest.mark.parametrize(("tail", "expected"), [(5, 200.0), (6, None)])
def test_p95_at_last_finite_boundary(
    tmp_path: Path, batch: dict[str, Any], tail: int, expected: float | None
):
    hist = metric(batch)["histogram"]
    hist["dataPoints"] = hist["dataPoints"][:1]
    hist["dataPoints"][0].update(
        count="100", bucketCounts=["0", "0", str(100 - tail), str(tail)]
    )
    report = read_otel(save(tmp_path, batch))
    assert report["p95_ms"] == expected
    assert bool(report["warnings"]) == (expected is None)
