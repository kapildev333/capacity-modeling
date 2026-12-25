"""Import one aligned OTLP/JSON delta window of HTTP server histograms."""

import json
import re
from collections.abc import Iterator
from itertools import accumulate
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from .io import parse_object
from .telemetry import _latency

_MAX_BYTES = 8 * 1024 * 1024
_DURATION = "http.server.request.duration"


def _integer(value: Any) -> int:
    # OTLP JSON serializes 64-bit integers as strings. Never round nanoseconds.
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        value = int(value)
    if type(value) is not int or not 0 <= value < 2**64:
        raise ValueError("invalid OTLP unsigned integer")
    return value


UInt64 = Annotated[int, BeforeValidator(_integer)]


class _Message(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)


class _Attribute(_Message):
    key: str
    value: dict[str, Any]


def _index(attrs: list[_Attribute]) -> dict[str, dict[str, Any]]:
    result = {a.key: a.value for a in attrs}
    if len(result) != len(attrs):
        raise ValueError("duplicate OTLP attribute")
    return result


class _Point(_Message):
    attributes: list[_Attribute]
    start: UInt64 = Field(alias="startTimeUnixNano")
    end: UInt64 = Field(alias="timeUnixNano")
    bounds: list[float] = Field(alias="explicitBounds", min_length=1)
    buckets: list[UInt64] = Field(alias="bucketCounts")
    count: UInt64
    flags: int = 0


class _Histogram(_Message):
    temporality: int = Field(alias="aggregationTemporality")
    points: list[_Point] = Field(alias="dataPoints", min_length=1)


class _Metric(_Message):
    name: str
    unit: str = ""
    histogram: dict[str, Any] | None = None


class _Scope(_Message):
    metrics: list[_Metric]


class _Resource(_Message):
    attributes: list[_Attribute]


class _ResourceMetrics(_Message):
    resource: _Resource
    scopes: list[_Scope] = Field(alias="scopeMetrics")


class _Batch(_Message):
    resources: list[_ResourceMetrics] = Field(alias="resourceMetrics")


def _points(batch: _Batch, service: str | None) -> Iterator[tuple[str, str, _Point]]:
    selected = service
    for resource in batch.resources:
        attrs = _index(resource.resource.attributes)
        name = attrs.get("service.name", {}).get("stringValue")
        # Canonicalize the resource once, even if it exports many series.
        identity = json.dumps(attrs, sort_keys=True)
        for scope in resource.scopes:
            for metric in scope.metrics:
                if metric.name != _DURATION:
                    continue
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("duration metric needs resource service.name")
                if service is not None and service != name:
                    continue
                if selected is not None and selected != name:
                    raise ValueError("select a single service from this OTLP batch")
                selected = name
                histogram = _Histogram.model_validate(metric.histogram)
                if metric.unit != "s" or histogram.temporality != 1:
                    raise ValueError("expected OTLP delta histogram in seconds")
                for point in histogram.points:
                    yield name, identity, point


def read_otel(path: str | Path, *, service: str | None = None) -> dict[str, Any]:
    """Summarize selected aggregate HTTP duration data without exposing attributes."""
    with Path(path).open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    batch = _Batch.model_validate(parse_object(raw, max_bytes=_MAX_BYTES))
    seen = set()
    reference = None
    totals: list[int] = []
    failed = 0
    for name, resource, point in _points(batch, service):
        if point.flags or not 0 < point.start < point.end:
            raise ValueError("missing data or invalid OTLP time window")
        if reference is None:
            reference = point
            totals = [0] * (len(point.bounds) + 1)
        if (reference.start, reference.end, reference.bounds) != (
            point.start,
            point.end,
            point.bounds,
        ):
            raise ValueError(
                "align OTLP timestamps and bucket bounds before aggregation"
            )
        attrs = _index(point.attributes)
        status = _integer(attrs.get("http.response.status_code", {}).get("intValue"))
        if not 100 <= status < 600:
            raise ValueError("invalid OTLP HTTP status")
        attrs["http.response.status_code"] = {"intValue": status}
        key = (resource, json.dumps(attrs, sort_keys=True))
        if key in seen:
            raise ValueError("duplicate OTLP duration stream")
        seen.add(key)
        if len(point.buckets) != len(totals) or sum(point.buckets) != point.count:
            raise ValueError("OTLP bucket counts disagree with count or bounds")
        if status >= 500:
            failed += point.count
        totals = [a + b for a, b in zip(totals, point.buckets, strict=True)]
    count = sum(totals)
    if reference is None or not count:
        raise ValueError("no duration observations for the selected service")
    seconds = (reference.end - reference.start) / 1e9
    cumulative = list(zip(reference.bounds, accumulate(totals[:-1]), strict=True))
    return {
        "service": name,
        "evaluation_unix": reference.end / 1e9,
        "window_seconds": seconds,
        "throughput_rps": count / seconds,
        "error_fraction": failed / count,
        **_latency(cumulative, count),
    }
