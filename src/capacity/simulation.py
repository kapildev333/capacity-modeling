"""Offline queue and sampling experiments with explicit assumptions and work bounds."""

from collections import deque
from fractions import Fraction
from heapq import heappop, heappush
from math import ceil, exp, lcm
from random import Random
from statistics import fmean
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from .core import HttpScenario, plan


class _Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, frozen=True
    )


class Experiment(_Input):
    schema_version: Literal["1.0"] = Field(alias="schema")


class Queue(Experiment):
    model: Literal["queue.v1"]
    arrival_rps: float = Field(ge=0, le=1e9)
    service_rps_per_server: float = Field(ge=0.001, le=1e9)
    servers: int = Field(ge=1, le=10000)
    wait_target_ms: float = Field(ge=0, le=1e9)


class Observation(_Input):
    peak_rps: float = Field(ge=0, le=1e9)
    tested_rps_per_pod: float = Field(ge=0.01, le=1e9)


class Sampled(Experiment):
    seed: int = Field(ge=0, lt=2**53)


class Risk(Sampled):
    model: Literal["risk.v1"]
    scenario: HttpScenario
    observations: list[Observation] = Field(min_length=2, max_length=1000)
    draws: int = Field(ge=1, le=100000)
    pods_per_zone: int = Field(ge=0, le=10**9)


class Events(Sampled):
    model: Literal["events.v1"]
    requests: int = Field(ge=1, le=100000)
    warmup_requests: int = Field(default=0, ge=0, le=100000)
    repetitions: int = Field(default=1, ge=1, le=100)
    arrival_rps: float = Field(ge=0.01, le=1e6)
    arrival_process: Literal["constant", "poisson"]
    service_process: Literal["constant", "exponential"]
    replicas: int = Field(ge=1, le=10000)
    db_slots: int = Field(default=1, ge=1, le=10000)
    app_ms: float = Field(ge=0.001, le=1e6)
    db_ms: float = Field(default=0, ge=0, le=1e6)
    timeout_ms: float = Field(ge=0.001, le=1e7)

    @model_validator(mode="after")
    def bound_work(self) -> Self:
        if (self.requests + self.warmup_requests) * self.repetitions > 200000:
            raise ValueError(
                "limit the experiment to 200000 arrivals including warm-up"
            )
        return self


def erlang_c(q: Queue) -> dict[str, Any]:
    """M/M/c delay probability via stable Erlang B recursion, avoiding factorials."""
    rate = Fraction(str(q.service_rps_per_server))
    demand = Fraction(str(q.arrival_rps))
    slack = q.servers * rate - demand
    utilization = demand / (q.servers * rate)
    result: dict[str, Any] = {
        "assumptions": "M/M/c, Poisson arrivals, exponential service, one unbounded FIFO queue.",
        "utilization": float(utilization),
        "stable": slack > 0,
        "probability_wait": None,
        "probability_wait_over_target": None,
        "mean_wait_ms": None,
        "mean_response_ms": None,
    }
    if slack <= 0:
        return {
            **result,
            "validity": "No stationary mean. Reduce demand or add servers.",
        }
    offered = float(demand / rate)
    blocking = 1.0
    for n in range(1, q.servers + 1):
        term = offered * blocking
        blocking = term / (n + term)
    delay = blocking / (float(1 - utilization) + float(utilization) * blocking)
    wait_ms = 1000 * delay / float(slack)
    return {
        **result,
        "validity": "Steady state only. The wait target excludes service time.",
        "probability_wait": delay,
        "probability_wait_over_target": delay
        * exp(-float(slack) * q.wait_target_ms / 1000),
        "mean_wait_ms": wait_ms,
        "mean_response_ms": wait_ms + 1000 / q.service_rps_per_server,
    }


def _percentile[T: (int, float)](ordered: list[T], percentile: int) -> T:
    return ordered[ceil(len(ordered) * percentile / 100) - 1]


def resample(q: Risk) -> dict[str, Any]:
    """Bootstrap paired peak and throughput measurements with replacement."""
    rng = Random(q.seed)
    template = q.scenario.model_dump(by_alias=True)
    counts = [
        plan({**template, **row.model_dump()}).total_units for row in q.observations
    ]
    sampled = sorted(rng.choices(counts, k=q.draws))
    fleet = q.pods_per_zone * q.scenario.zones
    return {
        "assumptions": "Independent, equally likely windows. Each demand and rate pair stays together.",
        "validity": "Tests pod count only. Check placement, dependencies and evidence separately. Sampling cannot expose an unseen tail.",
        "seed": q.seed,
        "draws": q.draws,
        "windows": len(counts),
        "candidate_pods": fleet,
        "observed_shortfall_fraction": sum(n > fleet for n in counts) / len(counts),
        "probability_shortfall": sum(n > fleet for n in sampled) / len(sampled),
        "p50_required_pods": _percentile(sampled, 50),
        "p95_required_pods": _percentile(sampled, 95),
        "p99_required_pods": _percentile(sampled, 99),
    }


def _exponential_ticks(rng: Random, mean: int) -> int:
    # Apply the sampled factor to integer ticks without rounding an absolute clock.
    numerator, denominator = rng.expovariate(1.0).as_integer_ratio()
    return (mean * numerator + denominator // 2) // denominator


def _trial(q: Events, rng: Random) -> tuple[list[float], int]:
    """Open arrivals, FIFO queues and cancellation. Hold app slots through DB service."""
    # For ties, complete service before cancellation, then process fresh arrivals.
    complete, app_done, expire, arrive = range(4)
    count = q.requests + q.warmup_requests
    # A common denominator represents all constant intervals exactly, including
    # e.g. 1000/700 ms. Random intervals have at least femtosecond resolution.
    durations = (
        1000 / Fraction(str(q.arrival_rps)),
        Fraction(str(q.app_ms)),
        Fraction(str(q.db_ms)),
        Fraction(str(q.timeout_ms)),
    )
    scale = lcm(10**12, *(value.denominator for value in durations))
    spacing, app, database, deadline = (int(value * scale) for value in durations)
    agenda: list[tuple[int, int, int]] = []
    arrivals: list[int] = []
    clock = 0
    for i in range(count):
        if q.arrival_process == "poisson":
            clock += _exponential_ticks(rng, spacing)
        else:
            clock = i * spacing
        arrivals.append(clock)
        heappush(agenda, (clock, arrive, i))
    waiting, running, db_waiting, in_db, finished = range(5)
    state = [waiting] * count
    app_queue: deque[int] = deque()
    db_queue: deque[int] = deque()
    app_free, db_free = q.replicas, q.db_slots
    elapsed: list[float] = []
    errors = 0

    def duration(mean_ticks: int) -> int:
        if q.service_process == "constant":
            return mean_ticks
        return _exponential_ticks(rng, mean_ticks)

    while agenda:
        now, event, job = heappop(agenda)
        stage = state[job]
        if stage == finished:
            continue  # A timeout or completion already released this job's slots.
        if event == arrive:
            app_queue.append(job)
            heappush(agenda, (now + deadline, expire, job))
        elif event == app_done and q.db_ms:
            state[job] = db_waiting
            db_queue.append(job)
        else:
            if stage == in_db:
                db_free += 1
            if stage != waiting:
                app_free += 1
            state[job] = finished
            if job >= q.warmup_requests:
                elapsed.append((now - arrivals[job]) / scale)
                errors += event == expire
        while app_queue and app_free:
            job = app_queue.popleft()
            if state[job] == waiting:
                app_free -= 1
                state[job] = running
                heappush(agenda, (now + duration(app), app_done, job))
        while db_queue and db_free:
            job = db_queue.popleft()
            if state[job] == db_waiting:
                db_free -= 1
                state[job] = in_db
                heappush(agenda, (now + duration(database), complete, job))
    return elapsed, errors


def discrete_events(q: Events) -> dict[str, Any]:
    rng = Random(q.seed)
    latencies: list[float] = []
    errors = 0
    trial_means = []
    for _ in range(q.repetitions):
        trial, failures = _trial(q, rng)
        latencies.extend(trial)
        errors += failures
        trial_means.append(fmean(trial))
    latencies.sort()
    # Service demand per offered request, before timeouts and queueing.
    per_ms = Fraction(str(q.arrival_rps)) / 1000
    app = Fraction(str(q.app_ms))
    db = Fraction(str(q.db_ms))
    offered = {
        "application": per_ms * (app + db) / q.replicas,
        "database": per_ms * db / q.db_slots,
    }
    return {
        "assumptions": f"{q.arrival_process} open arrivals, {q.service_process} service, FIFO queues. Each request holds its replica through database work.",
        "validity": "A finite run cannot establish steady-state stability. Includes timeouts in latency. No network, runtime overhead, autoscaling or retries.",
        "offered_utilization": {stage: float(load) for stage, load in offered.items()},
        "warnings": [
            f"Offered {stage} utilization reaches or exceeds 100%. There is no spare capacity at this stage."
            for stage, load in offered.items()
            if load >= 1
        ],
        "seed": q.seed,
        "repetitions": q.repetitions,
        "requests": len(latencies),
        "timeouts": errors,
        "error_fraction": errors / len(latencies),
        "mean_response_ms": fmean(latencies),
        "trial_means_ms": trial_means,
        "p50_ms": _percentile(latencies, 50),
        "p95_ms": _percentile(latencies, 95),
        "p99_ms": _percentile(latencies, 99),
    }


_EXPERIMENT = TypeAdapter(
    Annotated[Queue | Risk | Events, Field(discriminator="model")]
)


def simulate(raw: dict[str, Any]) -> dict[str, Any]:
    """Evaluate one versioned experiment independently of deployment plans."""
    q = _EXPERIMENT.validate_python(raw)
    if isinstance(q, Queue):
        report = erlang_c(q)
    elif isinstance(q, Risk):
        report = resample(q)
    else:
        report = discrete_events(q)
    return {"schema": q.schema_version, "model": q.model, **report}
