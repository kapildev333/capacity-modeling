"""Compare independent full scenarios for one HTTP workload."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .core import HttpDetails, HttpScenario, Label, Slots, plan


class Case(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: Label
    scenario: HttpScenario
    surge_per_zone: Slots = 0


class Matrix(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    schema_version: Literal["1.0"] = Field(alias="schema")
    cases: list[Case] = Field(min_length=2, max_length=32)

    @model_validator(mode="after")
    def same_workload(self) -> Self:
        if len({c.name for c in self.cases}) != len(self.cases):
            raise ValueError("case names must be unique")
        profiles = {c.scenario.profile for c in self.cases}
        if None in profiles or len(profiles) != 1:
            raise ValueError("all cases must identify the same HTTP profile")
        if len({c.scenario.hours for c in self.cases}) != 1:
            raise ValueError("use the same cost period for every case")
        return self


def _check(required: int | None, budget: int | None) -> dict[str, Any]:
    state = "unknown"
    if required is not None and budget is not None:
        state = "pass" if required <= budget else "fail"
    return {"required": required, "available": budget, "state": state}


def _rollout(case: Case, warm_per_zone: int) -> dict[str, Any]:
    s = case.scenario
    per_zone = warm_per_zone + case.surge_per_zone
    total = per_zone * s.zones
    connections = total * s.db_pool_per_pod if s.db_pool_per_pod is not None else None
    return {
        "surge_per_zone": case.surge_per_zone,
        "total_pods": total,
        "slots_per_zone": _check(per_zone, s.pod_slots_per_zone),
        "db_connections": _check(connections, s.db_connection_budget),
    }


def compare(raw: dict[str, Any]) -> dict[str, Any]:
    """Report deltas against the first case. Surge pods never count as serving."""
    cases = Matrix.model_validate(raw).cases
    today = datetime.now(UTC).date()
    plans = [plan(c.scenario.model_dump(by_alias=True), as_of=today) for c in cases]
    baseline = plans[0]
    rows: list[dict[str, Any]] = []
    for case, p in zip(cases, plans, strict=True):
        s = case.scenario
        d = p.details
        assert isinstance(d, HttpDetails)
        delta_cost = None
        if baseline.cost_usd is not None and p.cost_usd is not None:
            delta_cost = float(
                Decimal(str(p.cost_usd)) - Decimal(str(baseline.cost_usd))
            )
        rows.append(
            {
                "name": case.name,
                "peak_rps": s.peak_rps,
                "zones_lost": s.zones_lost,
                "skew_multiplier": s.skew_multiplier,
                "retry_multiplier": s.retry_multiplier,
                "effective_rps": d.effective_rps,
                "warm_status": p.status,
                "warm_pods": p.total_units,
                "warm_per_zone": d.pods_per_zone,
                "delta_pods": p.total_units - baseline.total_units,
                "cost_usd": p.cost_usd,
                "delta_cost_usd": delta_cost,
                "warm_constraints": [c.model_dump() for c in p.constraints],
                "rollout": _rollout(case, d.pods_per_zone),
                "warnings": p.warnings,
            }
        )
    return {
        "schema": "1.0",
        "baseline": cases[0].name,
        "profile": cases[0].scenario.profile,
        "hours": cases[0].scenario.hours,
        "assumptions": "Costs and demand use the warm fleet. Check rollout limits separately. Static overlap cannot establish transition safety.",
        "rows": rows,
    }
