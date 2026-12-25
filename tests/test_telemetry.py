import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from capacity.telemetry import query_prometheus, read_snapshot

EXAMPLE = Path("examples/evidence/prometheus.json")


def test_request_weighted_p95():
    report = read_snapshot(EXAMPLE)
    assert report["window_seconds"] is None
    assert report["throughput_rps"] == 1200
    assert report["p95_ms"] == 150
    assert report["error_fraction"] == 0.0025


def test_open_tail_is_unknown(tmp_path: Path):
    data = json.loads(EXAMPLE.read_text())
    data["buckets"]["data"]["result"][2]["value"][1] = "1100"
    path = tmp_path / "tail.json"
    path.write_text(json.dumps(data))
    report = read_snapshot(path)
    assert report["p95_ms"] is None
    assert report["warnings"]


@pytest.mark.parametrize(
    ("key", "index", "value"),
    [
        ("requests", 1, "NaN"),
        ("requests", 1, "-2"),
        ("requests", 1, "50"),
        ("buckets", 2, "1500"),
        ("buckets", 0, "1100"),
        ("buckets", 0, 100),
    ],
)
def test_bad_rates_fail_closed(tmp_path: Path, key: str, index: int, value: Any):
    data = json.loads(EXAMPLE.read_text())
    data[key]["data"]["result"][index]["value"][1] = value
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        read_snapshot(path)


@pytest.mark.parametrize(
    ("end", "job", "token"),
    [
        ("http://example.invalid", "demo", "private"),
        ("http://example.invalid", "demo", None),
        ("http://127.0.0.1", "demo", "private"),
        ("https://user:pw@example.invalid", "demo", None),
        ("http://example.invalid", 'demo"}', None),
        ("file:///bad", "demo", None),
        ("https://example.invalid:abc", "demo", None),
    ],
)
def test_bad_parameters(end: str, job: str, token: str | None):
    with pytest.raises(ValueError):
        query_prometheus(end, job=job, token=token)


def test_queries_align_and_filter_without_network(monkeypatch: pytest.MonkeyPatch):
    data = json.loads(EXAMPLE.read_text())
    calls = []

    def serve(request: httpx.Request):
        assert request.method == "GET"
        assert request.url.path == "/monitor/api/v1/query"
        assert request.headers["Authorization"] == "Bearer readonly"
        stamp = int(request.url.params["time"])
        calls.append(stamp)
        q = request.url.params["query"]
        assert '{job="test"}[5m]' in q
        response = data["requests" if "http_requests_total" in q else "buckets"]
        for row in response["data"]["result"]:
            row["value"][0] = stamp
        return httpx.Response(200, json=response)

    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: original(transport=httpx.MockTransport(serve), **kw),
    )
    assert (
        query_prometheus(
            "https://example.invalid/monitor/", job="test", token="readonly"
        )["p95_ms"]
        == 150
    )
    assert len(calls) == 2 and calls[0] == calls[1]


def test_redirects_refused(monkeypatch: pytest.MonkeyPatch):
    def redirect(request: httpx.Request):
        assert request.url.host == "example.invalid"
        return httpx.Response(302, headers={"Location": "https://other.invalid"})

    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: original(transport=httpx.MockTransport(redirect), **kw),
    )
    with pytest.raises(ValueError, match="request failed"):
        query_prometheus("https://example.invalid/", job="test", token="readonly")


@pytest.mark.parametrize(
    "problem",
    ["warnings", "missing", "duplicate", "mixed", "stale", "empty", "code", "idle"],
)
def test_incomplete_snapshot_is_rejected(tmp_path: Path, problem: str):
    data = json.loads(EXAMPLE.read_text())
    rows = data["requests"]["data"]["result"]
    if problem == "warnings":
        data["requests"]["warnings"] = ["partial response"]
    elif problem == "missing":
        del data["buckets"]
    elif problem == "duplicate":
        rows.append(rows[0])
    elif problem == "mixed":
        rows[0]["value"][0] -= 1
    elif problem == "stale":
        for row in rows:
            row["value"][0] -= 300
    elif problem == "empty":
        rows.clear()
    elif problem == "code":
        rows[0]["metric"]["code"] = "success"
    elif problem == "idle":
        for row in rows:
            row["value"][1] = "0"
    path = tmp_path / "partial.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        read_snapshot(path)


@pytest.mark.parametrize("problem", ["oversize", "stale"])
def test_bad_network_responses(monkeypatch: pytest.MonkeyPatch, problem: str):
    data = json.loads(EXAMPLE.read_text())

    def answer(request: httpx.Request):
        if problem == "oversize":
            return httpx.Response(200, content=b" " * 1048577)
        key = (
            "requests"
            if "http_requests_total" in request.url.params["query"]
            else "buckets"
        )
        return httpx.Response(200, json=data[key])

    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: original(transport=httpx.MockTransport(answer), **kw),
    )
    with pytest.raises(ValueError, match="too large|evaluation time"):
        query_prometheus("https://example.invalid/", job="test")
