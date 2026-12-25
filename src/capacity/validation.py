"""Score frozen predictions against independently measured service limits."""

from fractions import Fraction
from pathlib import Path
from statistics import median
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .io import parse_object

_MAX_BYTES = 8 * 1024 * 1024
Rate = Annotated[float, Field(ge=1e-6, le=1e15)]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/@+-]{0,127}$")]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Case(_Record):
    run_id: Identifier
    mode: Literal["normal", "zone_loss"]
    predicted_ceiling_rps: Rate
    measured_ceiling_rps: Rate
    target_rps: Rate
    predicted_feasible: bool
    worst_p95_ms: float = Field(ge=0)
    worst_error_fraction: float = Field(ge=0, le=1)
    five_minute_windows: int = Field(ge=0)
    dropped_iterations: int = Field(ge=0)
    generator_saturated: bool


class Outcome(_Record):
    cost_usd: float = Field(ge=0, le=1e15)
    slo_misses: int = Field(ge=0)
    false_alarms: int = Field(ge=0)


class Cycle(_Record):
    cycle_id: Identifier
    target_range_observed: bool
    current: Outcome
    proposed: Outcome


class Pilot(_Record):
    source: Literal["synthetic", "measured"]
    profile: Identifier
    frozen_before_testing: bool
    independent_holdouts: bool
    all_zones_rehearsed: bool
    planned_peak_rps: Rate | None = None
    p95_limit_ms: Rate
    error_fraction_limit: float = Field(gt=0, le=1)
    cases: list[Case] = Field(min_length=1, max_length=10000)
    shadow: list[Cycle] = Field(max_length=1000)


def _compare(
    cycles: list[Cycle], policy: Literal["proposed", "current"]
) -> dict[str, Any]:
    rows = [getattr(c, policy) for c in cycles]
    return {
        "cost_usd": round(sum(row.cost_usd for row in rows), 2),
        "slo_misses": sum(row.slo_misses for row in rows),
        "false_alarms": sum(row.false_alarms for row in rows),
    }


def validate(path: str | Path) -> dict[str, Any]:
    """Report pilot checks. Even a positive result requires service-owner review."""
    with Path(path).open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    pilot = Pilot.model_validate(parse_object(raw, max_bytes=_MAX_BYTES))
    cases = pilot.cases
    if len({c.run_id for c in cases}) != len(cases):
        raise ValueError("each holdout needs a unique run_id")
    if len({s.cycle_id for s in pilot.shadow}) != len(pilot.shadow):
        raise ValueError("each shadow cycle needs a unique cycle_id")
    if any(
        c.predicted_feasible and c.target_rps > c.predicted_ceiling_rps for c in cases
    ):
        raise ValueError("a feasible target cannot exceed the predicted ceiling")
    errors = {
        c.run_id: Fraction(str(c.predicted_ceiling_rps))
        / Fraction(str(c.measured_ceiling_rps))
        - 1
        for c in cases
    }
    med = median(map(abs, errors.values()))
    worst = max(errors, key=lambda k: errors[k])
    invalid = [
        c.run_id
        for c in cases
        if c.five_minute_windows < 3 or c.dropped_iterations or c.generator_saturated
    ]
    unsafe = [
        c.run_id
        for c in cases
        if c.predicted_feasible
        and (
            c.target_rps > c.measured_ceiling_rps
            or c.worst_p95_ms > pilot.p95_limit_ms
            or c.worst_error_fraction >= pilot.error_fraction_limit
        )
    ]
    modes = ("normal", "zone_loss")
    counts = {
        mode: sum(c.predicted_feasible for c in cases if c.mode == mode)
        for mode in modes
    }
    mode_errors = {
        mode: median(abs(errors[c.run_id]) for c in cases if c.mode == mode)
        for mode in modes
        if any(c.mode == mode for c in cases)
    }
    # An operator's declaration of representative shadow traffic alone cannot
    # substitute for testing the actual peak in each layout.
    peak = pilot.planned_peak_rps
    rejected = set(invalid) | set(unsafe)
    peak_runs = {
        mode: [
            c.run_id
            for c in cases
            if c.mode == mode
            and c.predicted_feasible
            and c.run_id not in rejected
            and peak is not None
            and c.target_rps >= peak
        ]
        for mode in modes
    }
    current = _compare(pilot.shadow, "current")
    proposed = _compare(pilot.shadow, "proposed")
    checks = {
        "ten_or_more_cases": len(cases) >= 10,
        "independent_and_frozen": pilot.frozen_before_testing
        and pilot.independent_holdouts,
        "valid_load": not invalid,
        "feasible_cases_in_both_modes": min(counts.values()) >= 3,
        "planned_peak_met_in_both_modes": all(peak_runs.values()),
        "worst_overprediction_at_most_20_percent": errors[worst] <= Fraction(1, 5),
        "all_zones_rehearsed": pilot.all_zones_rehearsed,
        "median_error_at_most_10_percent": med <= Fraction(1, 10)
        and all(error <= Fraction(1, 10) for error in mode_errors.values()),
        "no_false_safe_cases": not unsafe,
        "two_representative_cycles": sum(c.target_range_observed for c in pilot.shadow)
        >= 2,
        "no_shadow_slo_misses": proposed["slo_misses"] == 0,
    }
    blockers = [name for name, met in checks.items() if not met]
    if pilot.source != "measured":
        blockers.append("synthetic_data")
    return {
        "source": pilot.source,
        "profile": pilot.profile,
        "cases": len(cases),
        "planned_peak_rps": peak,
        "peak_runs_by_mode": peak_runs,
        "feasible_count_by_mode": counts,
        "median_absolute_percentage_error_by_mode": {
            mode: float(error * 100) for mode, error in mode_errors.items()
        },
        "median_absolute_percentage_error": float(med * 100),
        "worst_overprediction_percent": max(0.0, float(errors[worst] * 100)),
        "worst_overprediction_id": worst if errors[worst] > 0 else None,
        "false_safe_cases": unsafe,
        "invalid_load_cases": invalid,
        "shadow": {
            "cycles": len(pilot.shadow),
            "proposed": proposed,
            "current": current,
        },
        "checks": checks,
        "metrics_pass": all(checks.values()),
        "pass": not blockers,
        "blockers": blockers,
        "warning": "Operator-attested evidence. Verify raw runs and obtain service-owner sign-off before use.",
    }
