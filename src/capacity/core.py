"""Typed planning contracts and read-only sizing models.

Keep fraction arithmetic through allocation and constraint checks. Converting
the JSON numbers via their decimal representation avoids a spurious extra unit
when dividing e.g. 2.1 by 0.3. Output rates are estimates, returned as floats.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from fractions import Fraction
from math import ceil
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    RootModel,
    model_validator,
)

Model = Literal["http.v1", "worker.v1"]
Status = Literal["illustrative", "unverified", "infeasible", "feasible"]
Label = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/@+-]{0,127}$")]
Demand = Annotated[float, Field(ge=0, le=1e9)]
Slots = Annotated[int, Field(ge=0, le=10**9)]


def _iso_date(value: Any) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str) and len(value) == 10:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    raise ValueError("expected YYYY-MM-DD")


IsoDate = Annotated[date, BeforeValidator(_iso_date)]


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        frozen=True,
        serialize_by_alias=True,
        validate_default=True,
    )


class Measurement(_Contract):
    """Operator-attested range of a successful workload and failure test."""

    model: Model
    profile: Label
    measured_on: IsoDate
    expires_on: IsoDate
    max_rate_per_unit: float = Field(gt=0, le=1e9)
    max_total_units: int = Field(ge=1, le=10**9)
    zones_tested: int | None = Field(default=None, ge=1, le=32)
    zones_lost_tested: int = Field(default=0, ge=0, le=31)

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        if self.expires_on < self.measured_on:
            raise ValueError("expires_on must not precede measured_on")
        if (
            self.zones_tested is not None
            and self.zones_lost_tested >= self.zones_tested
        ):
            raise ValueError("tested topology must leave at least one serving zone")
        return self


class _Request(_Contract):
    schema_version: Literal["1.0"] = Field(alias="schema")
    evidence: Label | None = None
    profile: Label | None = None
    measurement: Measurement | None = None
    unit_hour_usd: float | None = Field(default=None, ge=0, le=1e6)
    hours: float = Field(default=730, gt=0, le=8784)


class HttpScenario(_Request):
    model: Literal["http.v1"]
    peak_rps: Demand
    tested_rps_per_pod: float = Field(ge=0.01, le=1e9)
    usable_fraction: float = Field(ge=0.01, le=1)
    zones: int = Field(ge=1, le=32)
    zones_lost: int = Field(ge=0, le=31)
    retry_multiplier: float = Field(default=1, ge=1, le=10)
    skew_multiplier: float = Field(default=1, ge=1, le=32)
    db_budget_qps: float | None = Field(default=None, ge=0, le=1e12)
    queries_per_request: float = Field(default=1, ge=0, le=1e6)
    pod_slots_per_zone: Slots | None = None
    db_pool_per_pod: Slots | None = None
    db_connection_budget: Slots | None = None

    @model_validator(mode="after")
    def check_topology(self) -> Self:
        if self.db_connection_budget is not None and self.db_pool_per_pod is None:
            raise ValueError("db_connection_budget requires db_pool_per_pod")
        remaining = self.zones - self.zones_lost
        if remaining < 1:
            raise ValueError("zones_lost must leave at least one serving zone")
        if self.skew_multiplier > remaining:
            raise ValueError(
                "skew_multiplier cannot put more than all traffic in one zone"
            )
        return self


class WorkerScenario(_Request):
    model: Literal["worker.v1"]
    arrival_jobs_s: Demand
    backlog_jobs: Slots
    drain_seconds: float = Field(ge=0.001, le=1e9)
    usable_jobs_s_per_worker: float = Field(ge=0.001, le=1e9)
    worker_slots: Slots | None = None


class Scenario(
    RootModel[Annotated[HttpScenario | WorkerScenario, Field(discriminator="model")]]
):
    """Flat, versioned request. Register new model tags here and in plan()."""

    model_config = ConfigDict(frozen=True)


class HttpDetails(_Contract):
    effective_rps: float
    usable_rps_per_pod: float
    pods_per_zone: int
    surviving_pods: int
    surviving_capacity_rps: float
    db_required_qps: float
    peak_only_pods: int
    reserve_pods: int
    reserve_cost_usd: float | None


class WorkerDetails(_Contract):
    required_jobs_s: float
    capacity_jobs_s: float
    drain_seconds: float


class Constraint(_Contract):
    name: str
    required: float
    available: float | None
    state: Literal["pass", "fail", "unknown"]


class Plan(_Contract):
    schema_version: Literal["1.0"] = Field(default="1.0", alias="schema")
    model: Model
    status: Status
    total_units: int
    unit: Literal["pod", "worker"]
    details: HttpDetails | WorkerDetails
    evidence: str | None
    evaluated_on: IsoDate | None
    constraints: list[Constraint]
    trace: list[str]
    cost_usd: float | None
    warnings: list[str]


def _fraction(x: float) -> Fraction:
    return Fraction(str(x))


def _constraint(name: str, need: Fraction | int, limit: float | None) -> Constraint:
    return Constraint(
        name=name,
        required=float(need),
        available=limit,
        state="unknown"
        if limit is None
        else "pass"
        if need <= _fraction(limit)
        else "fail",
    )


def _http(s: HttpScenario) -> tuple[HttpDetails, list[Constraint], list[str]]:
    demand = _fraction(s.peak_rps) * _fraction(s.retry_multiplier)
    usable = _fraction(s.tested_rps_per_pod) * _fraction(s.usable_fraction)
    remaining = s.zones - s.zones_lost
    skew = _fraction(s.skew_multiplier)
    per_zone = ceil(demand * skew / (remaining * usable))
    survivors = per_zone * remaining
    peak_only = ceil(demand / usable)
    extra = per_zone * s.zones - peak_only
    premium = (
        float(extra * _fraction(s.unit_hour_usd) * _fraction(s.hours))
        if s.unit_hour_usd is not None
        else None
    )
    queries = demand * _fraction(s.queries_per_request)
    limits = [_constraint("pod_slots_per_zone", per_zone, s.pod_slots_per_zone)]
    if s.queries_per_request:
        limits.append(_constraint("db_budget_qps", queries, s.db_budget_qps))
    if s.db_pool_per_pod is not None:
        limits.append(
            _constraint(
                "db_connection_budget",
                s.db_pool_per_pod * per_zone * s.zones,
                s.db_connection_budget,
            )
        )
    return (
        HttpDetails(
            peak_only_pods=peak_only,
            reserve_pods=extra,
            reserve_cost_usd=premium,
            effective_rps=float(demand),
            usable_rps_per_pod=float(usable),
            pods_per_zone=per_zone,
            surviving_pods=survivors,
            surviving_capacity_rps=float(survivors * usable / skew),
            db_required_qps=float(queries),
        ),
        limits,
        [
            "Steady state after rerouting. Equal warm pods per zone, no scale-up credit.",
            f"Demand with retries = {s.peak_rps} × {s.retry_multiplier} = {float(demand)} req/s.",
            f"Usable per pod = {s.tested_rps_per_pod} × {s.usable_fraction} = {float(usable)} req/s.",
            f"Pods per zone = ceil({float(demand)} × {s.skew_multiplier} / ({remaining} × {float(usable)})) = {per_zone}.",
            f"Deploy {per_zone} × {s.zones} = {per_zone * s.zones} pods. {survivors} survive.",
            f"Peak-only baseline = {peak_only} pods. Placement, skew and failover add {extra} pods.",
            f"Database demand = {float(demand)} × {s.queries_per_request} = {float(queries)} queries/s.",
        ],
    )


def _workers(
    s: WorkerScenario,
) -> tuple[int, WorkerDetails, list[Constraint], list[str]]:
    arrival = _fraction(s.arrival_jobs_s)
    rate = _fraction(s.usable_jobs_s_per_worker)
    needed = arrival + s.backlog_jobs / _fraction(s.drain_seconds)
    total = ceil(needed / rate)
    capacity = rate * total
    drain = s.backlog_jobs / (capacity - arrival) if s.backlog_jobs else Fraction(0)
    return (
        total,
        WorkerDetails(
            required_jobs_s=float(needed),
            capacity_jobs_s=float(capacity),
            drain_seconds=float(drain),
        ),
        [_constraint("worker_slots", total, s.worker_slots)],
        [
            f"Required rate = {s.arrival_jobs_s} + {s.backlog_jobs} / {s.drain_seconds} = {float(needed)} jobs/s.",
            f"Workers = ceil({float(needed)} / {s.usable_jobs_s_per_worker}) = {total}.",
            f"At {float(capacity)} jobs/s the initial backlog clears in {float(drain)} seconds.",
        ],
    )


def _evidence_warnings(
    s: HttpScenario | WorkerScenario, total: int, evaluated_on: date | None
) -> list[str]:
    warnings = []
    if not s.evidence:
        warnings.append("Missing evidence ID.")
    m = s.measurement
    if not m or evaluated_on is None:
        return [*warnings, "Missing measured workload envelope."]
    if not m.measured_on <= evaluated_on <= m.expires_on:
        warnings.append("Measurement expired or not yet valid.")
    if m.model != s.model or m.profile != s.profile:
        warnings.append("Measurement does not match the model and workload profile.")
    if isinstance(s, HttpScenario):
        rate = s.tested_rps_per_pod
        if s.queries_per_request and s.db_pool_per_pod is None:
            warnings.append("Database connection pool size was not supplied.")
        if s.zones != m.zones_tested:
            warnings.append("Zone count does not match tested topology.")
        if s.zones_lost > m.zones_lost_tested:
            warnings.append("Zone loss exceeds tested scope.")
    else:
        rate = s.usable_jobs_s_per_worker
    if rate > m.max_rate_per_unit or total > m.max_total_units:
        warnings.append("Rate or fleet size exceeds tested scope.")
    return warnings


def plan(raw: Scenario | dict[str, Any], *, as_of: date | None = None) -> Plan:
    """Evaluate the supplied assumptions without changing infrastructure.

    Specify a calendar date to reproduce an evidence check, otherwise use UTC.
    """
    s = Scenario.model_validate(raw).root
    unit: Literal["pod", "worker"]
    details: HttpDetails | WorkerDetails
    if isinstance(s, HttpScenario):
        unit = "pod"
        details, limits, trace = _http(s)
        total = details.pods_per_zone * s.zones
    else:
        unit = "worker"
        total, details, limits, trace = _workers(s)
    evaluated_on = (as_of or datetime.now(UTC).date()) if s.measurement else None
    synthetic = bool(s.evidence and s.evidence.casefold().startswith("synthetic-"))
    warnings = (
        ["Synthetic example. Replace assumptions with measurements."]
        if synthetic
        else _evidence_warnings(s, total, evaluated_on)
    )
    for limit in limits:
        if limit.state == "unknown":
            warnings.append(f"{limit.name} was not checked.")
        elif limit.state == "fail":
            warnings.append(f"{limit.name} is insufficient for the proposed load.")
    status: Status
    if any(c.state == "fail" for c in limits):
        status = "infeasible"
    elif synthetic:
        status = "illustrative"
    elif warnings:
        status = "unverified"
    else:
        status = "feasible"
    # These messages describe the limits of the calculation, independently
    # of the preceding resource checks and measurements.
    if status == "feasible":
        warnings.append(
            "Pilot validation was not checked. Verify the separate report for this profile and peak."
        )
    if total == 0:
        warnings.append("Zero demand. Apply any minimum warm fleet separately.")
    if isinstance(s, HttpScenario):
        if not s.zones_lost:
            warnings.append("No zone failure allowance requested.")
        if s.retry_multiplier > 1 or s.skew_multiplier > 1:
            warnings.append(
                "Skew and retries affect sizing. Their tested ranges are not checked by this model."
            )
    if (
        isinstance(details, WorkerDetails)
        and details.capacity_jobs_s == details.required_jobs_s
        and total
    ):
        warnings.append("No spare capacity beyond the required processing rate.")
    cost = None
    if s.unit_hour_usd is not None:
        cost = float(total * _fraction(s.unit_hour_usd) * _fraction(s.hours))
        trace.append(
            f"Cost = {total} × {s.hours} hours × {s.unit_hour_usd} USD/hour = {cost} USD."
        )
    return Plan(
        model=s.model,
        unit=unit,
        total_units=total,
        details=details,
        evidence=s.evidence,
        evaluated_on=evaluated_on,
        status=status,
        constraints=limits,
        warnings=warnings,
        cost_usd=cost,
        trace=trace,
    )
