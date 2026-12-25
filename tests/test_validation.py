import json
from pathlib import Path
from typing import Any

import pytest

from capacity.validation import validate

EXAMPLE = Path("examples/evidence/pilot.json")


@pytest.fixture
def pilot() -> dict[str, Any]:
    case = json.loads(EXAMPLE.read_text())
    case["source"] = "measured"
    return case


def run(tmp_path: Path, pilot: dict[str, Any]) -> dict[str, Any]:
    path = tmp_path / "pilot.json"
    path.write_text(json.dumps(pilot))
    return validate(path)


def test_synthetic_does_not_clear_pilot_gates():
    result = validate(EXAMPLE)
    assert result["metrics_pass"] and not result["pass"]
    assert result["blockers"] == ["synthetic_data"]
    assert result["worst_overprediction_percent"] == pytest.approx(90 / 1210 * 100)
    assert result["worst_overprediction_id"] == "run-07"
    assert result["median_absolute_percentage_error"] == pytest.approx(4.628748)
    assert result["shadow"]["proposed"]["cost_usd"] == 163


def test_exact_error_boundary(tmp_path: Path, pilot: dict[str, Any]):
    for row in pilot["cases"]:
        row.update(
            predicted_ceiling_rps=110,
            measured_ceiling_rps=100,
            target_rps=90,
            worst_p95_ms=200,
        )
    assert run(tmp_path, pilot)["pass"]
    for row in pilot["cases"]:
        row["predicted_ceiling_rps"] = 110.01
    assert run(tmp_path, pilot)["blockers"] == ["median_error_at_most_10_percent"]


def test_independent_modes_and_shadow_required(tmp_path: Path, pilot: dict[str, Any]):
    pilot.update(
        cases=pilot["cases"][:5], frozen_before_testing=False, all_zones_rehearsed=False
    )
    pilot["shadow"][0]["target_range_observed"] = False
    pilot["shadow"][1]["proposed"]["slo_misses"] = 1
    report = run(tmp_path, pilot)
    assert not report["pass"]
    assert set(report["blockers"]) == {
        "ten_or_more_cases",
        "independent_and_frozen",
        "all_zones_rehearsed",
        "feasible_cases_in_both_modes",
        "two_representative_cycles",
        "no_shadow_slo_misses",
    }


def test_false_safe_and_invalid_load(tmp_path: Path, pilot: dict[str, Any]):
    cases = pilot["cases"]
    cases[0]["worst_error_fraction"] = 0.005
    cases[1]["worst_p95_ms"] = 201
    cases[2]["generator_saturated"] = True
    cases[3]["target_rps"] = 2300
    cases[4]["dropped_iterations"] = 1
    cases[5]["five_minute_windows"] = 2
    result = run(tmp_path, pilot)
    assert not result["pass"]
    assert result["false_safe_cases"] == ["run-01", "run-02", "run-04"]
    assert result["invalid_load_cases"] == ["run-03", "run-05", "run-06"]


@pytest.mark.parametrize(
    ("group", "field", "value"),
    [
        ("cases", "run_id", "run-02"),
        ("shadow", "cycle_id", "peak-2"),
        ("cases", "target_rps", 3000),
        ("cases", "measured_ceiling_rps", 0),
        ("cases", "predicted_feasible", "true"),
    ],
)
def test_bad_evidence_rejected(
    tmp_path: Path, pilot: dict[str, Any], group: str, field: str, value: Any
):
    pilot[group][0][field] = value
    with pytest.raises(ValueError):
        run(tmp_path, pilot)


def test_repeated_attestation_is_rejected(tmp_path: Path):
    path = tmp_path / "duplicate.json"
    raw = EXAMPLE.read_text().replace(
        '"source": "synthetic"', '"source":"synthetic","source":"measured"'
    )
    path.write_text(raw)
    with pytest.raises(ValueError, match="unique keys"):
        validate(path)
