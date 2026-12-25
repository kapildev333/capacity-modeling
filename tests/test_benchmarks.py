import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import RedirectResponse, StreamingResponse

from labs.benchmark import (
    MAX_BYTES,
    Experiment,
    Sample,
    _request,
    aggregate,
    run,
    summarize,
)
from labs.measure import serve_app

SAMPLE = Path(__file__).parents[1] / "labs/sample"


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1:8000/?key=x",
        "http://127.0.0.1:8000/path#secret",
        "http://127.0.0.1:8000@other.test/",
        "http://127.0.0.1:8000/../path",
        "http://127.0.0.1:8000/%2f",
        "http://127.0.0.1:22/",
        "http://127.0.0.1:65536/",
        "http://127.0.0.2:8000/",
        "https://other.test/",
        "http://localhost:8000/",
    ],
)
def test_only_literal_loopback_and_simple_paths(target: str) -> None:
    with pytest.raises(ValueError):
        Experiment(target=target, authorize_local=True)


def test_explicit_permission_and_bounds() -> None:
    url = "http://127.0.0.1:8080/health"
    with pytest.raises(ValueError):
        Experiment(target=url)
    assert Experiment(target=url, authorize_local=True).target == url
    with pytest.raises(ValueError):
        Experiment(rates=(99, 100), seconds=300, repeats=3)
    with pytest.raises(ValueError):
        Experiment(rates=(30,), seconds=0)
    with pytest.raises(ValueError):
        Experiment(repeats=11)
    with pytest.raises(ValueError):
        Experiment(seed=-1)


def test_reproducible_blocks() -> None:
    config = Experiment(seed=42)
    rows = list(config.schedule())
    assert rows == list(config.schedule())
    assert rows != list(Experiment(seed=9).schedule())
    for trial in [1, 2, 3]:
        assert sorted(rate for t, rate in rows if t == trial) == [10, 30, 60]


def test_invalid_data_and_variance() -> None:
    samples = [Sample(0, 0, 0, 50, "200"), Sample(1, 500, 0, 100, "503")]
    miss = summarize(samples, 2, 1)
    assert miss["verdict"] == "fail" and miss["error_fraction"] == 0.5
    assert miss["p95_ms"] == 100 and miss["goodput_rps"] == 1
    drop = summarize([Sample(0, 0, 500, None, "dropped")], 1, 1)
    assert drop["verdict"] == "invalid" and drop["p95_ms"] is None
    assert next(aggregate([{**drop, "rate": 2}]))["p95_ms_mean"] is None
    assert next(aggregate([{**miss, "rate": 2}]))["p95_ms_variance"] is None
    result = next(
        aggregate([{**row, "rate": 2} for row in [miss, drop, {**miss, "p95_ms": 120}]])
    )
    assert result["valid"] == 2 and result["windows"] == 3
    assert result["p95_ms_mean"] == 110 and result["p95_ms_variance"] == 200


@pytest.mark.anyio
async def test_no_redirect_and_size_limit() -> None:
    app = FastAPI()

    @app.get("/r")
    async def redirect() -> RedirectResponse:
        return RedirectResponse("/large", status_code=302)

    @app.get("/large")
    async def large() -> StreamingResponse:
        return StreamingResponse(iter([b"v" * (MAX_BYTES + 1)]))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), follow_redirects=True
    ) as client:
        assert await _request(client, "http://test/r") == "302"
        assert await _request(client, "http://test/large") == "too_large"


def test_fresh_results_and_redaction(tmp_path: Path) -> None:
    target = FastAPI()

    @target.get("/hidden")
    async def response() -> str:
        return "fixture-body"

    output = tmp_path / "result"
    with serve_app(target) as port:
        config = Experiment(
            target=f"http://127.0.0.1:{port}/hidden",
            authorize_local=True,
            seconds=1,
            repeats=1,
            rates=(1,),
        )
        assert run(config, output) == 0
        with pytest.raises(FileExistsError):
            run(config, output)
    for file in output.iterdir():
        data = file.read_text()
        assert "fixture-body" not in data and "hidden" not in data
    assert read_rows(output / "raw.csv")[0]["outcome"] == "200"
    metadata = json.loads((output / "metadata.json").read_text())
    assert metadata["versions"]["python"] == ".".join(map(str, sys.version_info[:3]))
    assert metadata["source_sha256"] == {
        name: hashlib.sha256((SAMPLE.parent / name).read_bytes()).hexdigest()
        for name in ("benchmark.py", "demo.py", "measure.py", "service.py")
    }
    assert not (output / ".metadata.tmp").exists()


def test_interrupted_run_keeps_complete_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "partial"
    config = Experiment(
        target="http://127.0.0.1:8080/test",
        authorize_local=True,
        rates=(1,),
        seconds=1,
        repeats=3,
    )
    calls = 0

    async def interrupted(url: str, rate: int, seconds: int) -> list[Sample]:
        nonlocal calls
        calls += 1
        if calls == 3:
            assert len(read_rows(output / "raw.csv")) == 2
            assert len(read_rows(output / "windows.csv")) == 2
            raise InterruptedError("synthetic interruption")
        return [Sample(0, 0, 0, 10, "200" if calls == 1 else "503")]

    monkeypatch.setattr("labs.benchmark._window", interrupted)
    with pytest.raises(InterruptedError):
        run(config, output)
    assert [r["outcome"] for r in read_rows(output / "raw.csv")] == ["200", "503"]
    assert [r["verdict"] for r in read_rows(output / "windows.csv")] == ["pass", "fail"]
    assert not (output / "metadata.json").exists()
    assert not (output / "summary.csv").exists()


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("directory", [SAMPLE, SAMPLE / "control"])
def test_recompute_published_tables(directory: Path) -> None:
    metadata = json.loads((directory / "metadata.json").read_text())
    for filename in ("raw.csv", "windows.csv", "summary.csv"):
        assert (
            hashlib.sha256((directory / filename).read_bytes()).hexdigest()
            == metadata["sha256"][filename]
        )
    config = Experiment(
        rates=tuple(metadata["rates"]),
        seconds=metadata["seconds"],
        repeats=metadata["repeats"],
        slots=metadata["demo"]["slots"],
        seed=metadata["seed"],
    )
    raw = read_rows(directory / "raw.csv")
    assert Counter(row["order"] for row in raw) == {
        str(n): rate * config.seconds
        for n, (_, rate) in enumerate(config.schedule(), 1)
    }
    windows = []
    for order, (trial, rate) in enumerate(config.schedule(), 1):
        samples = [
            Sample(
                int(r["index"]),
                float(r["scheduled_ms"]),
                float(r["lag_ms"]),
                float(r["latency_ms"]) if r["latency_ms"] else None,
                r["outcome"],
            )
            for r in raw
            if int(r["order"]) == order
        ]
        windows.append(
            {
                "order": order,
                "trial": trial,
                "rate": rate,
                **summarize(samples, rate, config.seconds),
            }
        )
    for name, rows in [
        ("windows.csv", windows),
        ("summary.csv", list(aggregate(windows))),
    ]:
        expected = io.StringIO()
        csv_out = csv.DictWriter(
            expected, fieldnames=list(rows[0]), lineterminator="\n"
        )
        csv_out.writeheader()
        csv_out.writerows(rows)
        assert expected.getvalue() == (directory / name).read_text()
