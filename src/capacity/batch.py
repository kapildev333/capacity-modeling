"""Plan named, independent HTTP services and workers in one offline call."""

from datetime import UTC, date, datetime
from fractions import Fraction
from typing import Any, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .core import IsoDate, Label, Plan, Scenario, Status, plan


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        serialize_by_alias=True,
        allow_inf_nan=False,
        frozen=True,
    )


class Workload(_Contract):
    """One complete scenario. The label is an identifier, never a file path."""

    name: Label
    scenario: Scenario


class Manifest(_Contract):
    """Versioned batch request with stable, case-sensitive workload names."""

    schema_version: Literal["1.0"] = Field(alias="schema")
    workloads: list[Workload] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_names(self) -> Self:
        names = {workload.name for workload in self.workloads}
        if len(names) != len(self.workloads):
            raise ValueError("workload names must be unique")
        return self


class StatusCounts(_Contract):
    feasible: int = Field(ge=0)
    infeasible: int = Field(ge=0)
    illustrative: int = Field(ge=0)
    unverified: int = Field(ge=0)


class UnitTotals(_Contract):
    pod: int = Field(ge=0)
    worker: int = Field(ge=0)


class WorkloadResult(_Contract):
    name: Label
    plan: Plan


class BatchResult(_Contract):
    """Independent planning results. Joint deployment feasibility is not evaluated."""

    schema_version: Literal["1.0"] = Field(alias="schema")
    evaluated_on: IsoDate | None
    workloads: list[WorkloadResult] = Field(min_length=1, max_length=100)
    status_counts: StatusCounts
    total_units: UnitTotals
    hours: float | None
    total_cost_usd: float | None
    all_feasible: bool
    warnings: list[str]


def batch(
    raw: Manifest | dict[str, Any], *, as_of: date | None = None
) -> dict[str, Any]:
    """Validate the entire manifest before planning. No workload shares a budget."""
    manifest = Manifest.model_validate(
        raw.model_dump(by_alias=True) if isinstance(raw, Manifest) else raw
    )
    if as_of is not None and type(as_of) is not date:
        raise TypeError("as_of must be a calendar date")
    day = as_of or datetime.now(UTC).date()
    counts = dict.fromkeys(get_args(Status), 0)
    units = {"pod": 0, "worker": 0}
    periods: set[float] = set()
    costs: list[Fraction] = []
    rows: list[WorkloadResult] = []
    has_evidence_date = False
    for item in manifest.workloads:
        result = plan(item.scenario, as_of=day)
        rows.append(WorkloadResult(name=item.name, plan=result))
        counts[result.status] += 1
        units[result.unit] += result.total_units
        periods.add(item.scenario.root.hours)
        if result.cost_usd is not None:
            costs.append(Fraction(str(result.cost_usd)))
        if result.evaluated_on is not None:
            has_evidence_date = True

    hours = next(iter(periods)) if len(periods) == 1 else None
    warnings = [
        "Each workload is checked independently. Shared limits and pilot readiness require separate review.",
        "Totals include every requested workload, including any infeasible or illustrative plans.",
    ]
    if hours is None:
        warnings.append(
            "Cost periods differ. Compare individual workload costs separately."
        )
    if len(costs) != len(rows):
        warnings.append("Missing unit prices. No partial cost total is reported.")
    if max(units.values()) >= 2**53:
        warnings.append("Read large integer totals with a lossless JSON parser.")
    return BatchResult.model_validate(
        {
            "schema": manifest.schema_version,
            "evaluated_on": day if has_evidence_date else None,
            "workloads": rows,
            "status_counts": counts,
            "total_units": units,
            "hours": hours,
            "total_cost_usd": float(sum(costs))
            if hours is not None and len(costs) == len(rows)
            else None,
            "all_feasible": counts["feasible"] == len(rows),
            "warnings": warnings,
        }
    ).model_dump(mode="json", by_alias=True)
