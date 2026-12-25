"""Read-only Prometheus collector for classic HTTP duration histograms."""

import math
import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from .io import parse_object

_MAX_BYTES = 1024 * 1024


def _vector(response: Any, label: str) -> tuple[float, dict[str, float]]:
    """Discard labels other than the aggregate dimension requested."""
    try:
        if (
            response["status"] != "success"
            or response.get("warnings")
            or response.get("infos")
        ):
            raise ValueError("partial or unsuccessful Prometheus response")
        data = response["data"]
        if data["resultType"] != "vector" or not data["result"]:
            raise ValueError("no usable Prometheus samples")
        rates: dict[str, float] = {}
        times = set()
        for sample in data["result"]:
            key = sample["metric"][label]
            if (
                not isinstance(key, str)
                or key in rates
                or set(sample["metric"]) != {label}
            ):
                raise ValueError("expected one aggregate per label")
            stamp, raw = sample["value"]
            if type(stamp) not in (float, int) or not isinstance(raw, str):
                raise TypeError("invalid Prometheus sample")
            times.add(float(stamp))
            rate = float(raw)
            if not 0 <= rate <= 1e15:
                raise ValueError("invalid event rate")
            rates[key] = rate
        if len(times) != 1 or not 0 < next(iter(times)) <= 253402300799:
            raise ValueError("inconsistent sample timestamps")
        return times.pop(), rates
    except (AttributeError, KeyError, OverflowError, TypeError) as exc:
        raise ValueError("malformed Prometheus vector") from exc


def _summarize(snapshot: Any) -> dict[str, Any]:
    if not isinstance(snapshot, dict) or not {"requests", "buckets"}.issubset(snapshot):
        raise ValueError("expected requests and buckets vectors")
    stamp, counters = _vector(snapshot["requests"], "code")
    hist_stamp, histogram = _vector(snapshot["buckets"], "le")
    if stamp != hist_stamp:
        raise ValueError("counters and histogram must use the same evaluation time")
    if any(not re.fullmatch(r"[1-5][0-9]{2}", code) for code in counters):
        raise ValueError("expected three-digit HTTP status codes")
    total = math.fsum(counters.values())
    if total <= 0:
        raise ValueError("cannot estimate latency without traffic")
    failed = math.fsum(v for k, v in counters.items() if k.startswith("5"))
    count = histogram.pop("+Inf", None)
    if not histogram or count is None or not math.isclose(total, count, rel_tol=0.01):
        raise ValueError("incomplete histogram or inconsistent request totals")
    return {
        "evaluation_unix": stamp,
        "window_seconds": None,
        "throughput_rps": total,
        "error_fraction": failed / total,
        **_latency(sorted((float(k), v) for k, v in histogram.items()), count),
    }


def _latency(cumulative: Sequence[tuple[float, float]], count: float) -> dict[str, Any]:
    # Classic buckets are cumulative rates. A percentile in the open tail
    # cannot be bounded, even when we have a last finite boundary.
    lower = prev = 0.0
    p95 = None
    for upper, rate in cumulative:
        if not lower < upper <= 1e9 or not prev <= rate <= count:
            raise ValueError("invalid classic duration histogram")
        target = count * 0.95
        if p95 is None and rate >= target and rate > prev:
            p95 = lower + (upper - lower) * (target - prev) / (rate - prev)
        lower, prev = upper, rate
    return {
        "p95_ms": round(p95 * 1000, 9) if p95 is not None else None,
        "warnings": []
        if p95 is not None
        else ["p95 is in the open +Inf bucket. Add a wider finite bucket."],
    }


def read_snapshot(path: str | Path) -> dict[str, Any]:
    """Read two previously aggregated instant-query responses, without network I/O."""
    with Path(path).open("rb") as f:
        raw = f.read(2 * _MAX_BYTES + 1)
    return _summarize(parse_object(raw, max_bytes=2 * _MAX_BYTES))


def query_prometheus(
    endpoint: str, *, job: str, token: str | None = None
) -> dict[str, Any]:
    """Query a trusted operator-supplied Prometheus base URL from the CLI only."""
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", job):
        raise ValueError("invalid Prometheus job")
    try:
        base = httpx.URL(endpoint)
    except httpx.InvalidURL as exc:
        raise ValueError("invalid Prometheus base URL") from exc
    if (
        base.scheme not in ("http", "https")
        or not base.host
        or base.userinfo
        or base.query
        or base.fragment
        or (base.scheme == "http" and (token or base.host not in ("127.0.0.1", "::1")))
    ):
        raise ValueError(
            "Use HTTPS without URL credentials, query or fragment. Plain HTTP is only allowed on literal loopback without tokens."
        )
    selector = '{job="' + job + '"}[5m]'
    queries = {
        "requests": f"sum by (code) (rate(http_requests_total{selector}))",
        "buckets": f"sum by (le) (rate(http_request_duration_seconds_bucket{selector}))",
    }
    stamp = int(time.time())
    snapshot = {}
    headers = {"Authorization": "Bearer " + token} if token else {}
    try:
        with httpx.Client(
            timeout=10, trust_env=False, follow_redirects=False, headers=headers
        ) as client:
            for name, query in queries.items():
                with client.stream(
                    "GET",
                    str(base).rstrip("/") + "/api/v1/query",
                    params={"query": query, "time": stamp, "timeout": "8s"},
                ) as response:
                    response.raise_for_status()
                    body = bytearray()
                    for chunk in response.iter_bytes(chunk_size=65536):
                        body.extend(chunk)
                        if len(body) > _MAX_BYTES:
                            raise ValueError("Prometheus response too large")
                    snapshot[name] = parse_object(bytes(body), max_bytes=_MAX_BYTES)
    except (httpx.HTTPError, UnicodeError) as exc:
        raise ValueError(
            "Prometheus request failed. Check endpoint, credentials and availability."
        ) from exc
    report = _summarize(snapshot)
    if report["evaluation_unix"] != stamp:
        raise ValueError("unexpected Prometheus evaluation time")
    return {"job": job, **report, "window_seconds": 300}
