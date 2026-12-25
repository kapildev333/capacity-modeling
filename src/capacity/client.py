"""Synchronous, reusable v1 client for a trusted planner origin."""

from __future__ import annotations

import math
import os
import re
from fractions import Fraction
from time import monotonic
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx

from .batch import BatchResult, Manifest
from .core import HttpDetails, Plan, Scenario
from .io import MAX_BATCH, MAX_BODY, parse_object

DEFAULT_URL = "http://127.0.0.1:8000"


class ClientError(ValueError):
    """A sanitized transport, configuration or response error."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _origin(url: str) -> str:
    try:
        parsed = urlsplit(url)
        port = parsed.port
        origin = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):
        raise ClientError("Invalid planner origin") from None
    if (
        not re.fullmatch(
            r"https?://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[1-9][0-9]{0,4})?/?", url
        )
        or not origin.host
        or port == 0
        or origin.path != "/"
        or (
            origin.scheme != "https"
            and not (origin.scheme == "http" and origin.host == "127.0.0.1")
        )
    ):
        raise ClientError("Set a trusted HTTPS origin or http://127.0.0.1 with a port")
    return str(origin).rstrip("/")


def _match(request: Scenario, result: Plan) -> None:
    kind = request.root.model
    if (
        kind != result.model
        or result.unit != ("pod" if kind == "http.v1" else "worker")
        or result.total_units < 0
        or isinstance(result.details, HttpDetails) != (kind == "http.v1")
        or result.evidence != request.root.evidence
    ):
        raise ClientError("Planner response does not match the scenario")


class Client:
    """Owns a connection pool. Use as a context manager or call close()."""

    def __init__(self, url: str = DEFAULT_URL, *, api_key: str, timeout: float = 5.0):
        if (
            not isinstance(api_key, str)
            or len(api_key) < 32
            or len(set(api_key)) < 8
            or not api_key.isascii()
            or not api_key.isprintable()
            or " " in api_key
        ):
            raise ClientError("Supply a valid planner API key")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ClientError("Timeout must be finite and positive")
        self._timeout = timeout
        self._http = httpx.Client(
            base_url=_origin(url),
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            headers={
                "Authorization": "Bearer " + api_key,
                "Accept-Encoding": "identity",
                "Content-Type": "application/json",
            },
        )

    @classmethod
    def from_env(cls, *, timeout: float = 5.0) -> Self:
        return cls(
            os.environ.get("CAPACITY_URL", DEFAULT_URL),
            api_key=os.environ.get("CAPACITY_API_KEY", ""),
            timeout=timeout,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        typ: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _post(self, path: str, data: bytes, limit: int) -> dict[str, Any]:
        if len(data) > limit:
            raise ClientError("Planner request exceeds its size limit")
        if self._http.is_closed:
            raise ClientError("Planner client is closed")
        deadline = monotonic() + self._timeout
        try:
            with self._http.stream("POST", path, content=data) as response:
                if response.status_code != 200:
                    raise ClientError(
                        f"Planner returned HTTP {response.status_code}",
                        response.status_code,
                    )
                if (
                    response.headers.get("content-type", "")
                    .partition(";")[0]
                    .strip()
                    .lower()
                    != "application/json"
                    or response.headers.get("content-encoding", "identity")
                    != "identity"
                ):
                    raise ClientError("Expected uncompressed JSON from planner")
                body = bytearray()
                for block in response.iter_raw():
                    if monotonic() >= deadline:
                        raise ClientError("Planner response timed out")
                    if len(body) + len(block) > 4 * limit:
                        raise ClientError("Planner response exceeds its size limit")
                    body.extend(block)
        except httpx.HTTPError:
            raise ClientError("Planner connection failed or timed out") from None
        try:
            raw = parse_object(bytes(body), max_bytes=4 * limit)
            if raw.get("schema") != "1.0":
                raise ValueError
            return raw
        except ValueError:
            raise ClientError("Invalid planner response") from None

    def plan(self, raw: Scenario | dict[str, Any]) -> Plan:
        request = Scenario.model_validate(raw)
        data = self._post(
            "/v1/plans",
            request.model_dump_json(by_alias=True, exclude_unset=True).encode(),
            MAX_BODY,
        )
        try:
            result = Plan.model_validate(data)
        except ValueError:
            raise ClientError("Invalid plan contract") from None
        _match(request, result)
        return result

    def batch(self, raw: Manifest | dict[str, Any]) -> BatchResult:
        manifest = Manifest.model_validate(raw)
        data = self._post(
            "/v1/batches",
            manifest.model_dump_json(by_alias=True, exclude_unset=True).encode(),
            MAX_BATCH,
        )
        try:
            result = BatchResult.model_validate(data)
        except ValueError:
            raise ClientError("Invalid batch contract") from None
        statuses: list[str] = [w.plan.status for w in result.workloads]
        periods = {item.scenario.root.hours for item in manifest.workloads}
        hours = next(iter(periods)) if len(periods) == 1 else None
        costs = [
            Fraction(str(row.plan.cost_usd))
            for row in result.workloads
            if row.plan.cost_usd is not None
        ]
        try:
            total_cost = (
                float(sum(costs))
                if hours is not None and len(costs) == len(result.workloads)
                else None
            )
        except OverflowError:
            raise ClientError("Invalid batch cost") from None
        if (
            len(manifest.workloads) != len(result.workloads)
            or result.hours != hours
            or result.total_cost_usd != total_cost
            or result.all_feasible != all(s == "feasible" for s in statuses)
            or any(
                statuses.count(k) != v
                for k, v in result.status_counts.model_dump().items()
            )
            or any(
                sum(w.plan.total_units for w in result.workloads if w.plan.unit == unit)
                != n
                for unit, n in result.total_units.model_dump().items()
            )
        ):
            raise ClientError("Inconsistent batch response")
        for item, row in zip(manifest.workloads, result.workloads, strict=True):
            if item.name != row.name:
                raise ClientError("Unexpected workload in batch response")
            if (item.scenario.root.unit_hour_usd is None) != (
                row.plan.cost_usd is None
            ):
                raise ClientError("Inconsistent workload cost")
            _match(item.scenario, row.plan)
        return result
