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
    pilot["planned_peak_rps"] = 90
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
        "planned_peak_met_in_both_modes",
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


def test_zone_loss_misses_cannot_hide_in_pooled_metrics(
    tmp_path: Path, pilot: dict[str, Any]
):
    pilot["planned_peak_rps"] = 90
    for i, case in enumerate(pilot["cases"]):
        case.update(
            mode="normal" if i < 6 else "zone_loss",
            target_rps=90,
            measured_ceiling_rps=100,
            predicted_ceiling_rps=100 if i < 6 else 150,
        )
    report = run(tmp_path, pilot)
    assert report["median_absolute_percentage_error"] == 0
    assert report["median_absolute_percentage_error_by_mode"]["zone_loss"] == 50
    assert report["blockers"] == [
        "worst_overprediction_at_most_20_percent",
        "median_error_at_most_10_percent",
    ]


def test_insufficient_feasible_cases(tmp_path: Path, pilot: dict[str, Any]):
    for i, case in enumerate(pilot["cases"]):
        case["predicted_feasible"] = i in (0, 9)
    report = run(tmp_path, pilot)
    assert report["feasible_count_by_mode"] == {"normal": 1, "zone_loss": 1}
    assert report["blockers"] == ["feasible_cases_in_both_modes"]


def test_small_error_cannot_override_missed_peak(tmp_path: Path, pilot: dict[str, Any]):
    pilot["cases"][0].update(
        predicted_ceiling_rps=1280, measured_ceiling_rps=1150, target_rps=1200
    )
    report = run(tmp_path, pilot)
    assert report["checks"]["median_error_at_most_10_percent"]
    assert report["blockers"] == ["no_false_safe_cases"]


@pytest.mark.parametrize("missing", [False, True])
def test_insufficient_peak_evidence(
    tmp_path: Path, pilot: dict[str, Any], missing: bool
):
    if missing:
        del pilot["planned_peak_rps"]
    else:
        for case in pilot["cases"]:
            case["target_rps"] = 1
    report = run(tmp_path, pilot)
    assert report["blockers"] == ["planned_peak_met_in_both_modes"]


def test_peak_coverage_requires_valid_feasible_runs(
    tmp_path: Path, pilot: dict[str, Any]
):
    pilot["cases"][-1]["dropped_iterations"] = 1
    pilot["cases"][-2]["predicted_feasible"] = False
    report = run(tmp_path, pilot)
    assert report["peak_runs_by_mode"]["zone_loss"] == []
    assert not report["checks"]["planned_peak_met_in_both_modes"]


def test_worst_overprediction_boundary(tmp_path: Path, pilot: dict[str, Any]):
    case = pilot["cases"][0]
    case.update(predicted_ceiling_rps=2400, measured_ceiling_rps=2000)
    assert run(tmp_path, pilot)["pass"]
    for value in (2400.01, 100000):
        case["predicted_ceiling_rps"] = value
        assert run(tmp_path, pilot)["blockers"] == [
            "worst_overprediction_at_most_20_percent"
        ]


def test_stricter_policy_can_block_measured_cases(
    tmp_path: Path, pilot: dict[str, Any]
):
    default = run(tmp_path, pilot)
    assert default["pass"]
    assert default["policy"]["mode"] == "pilot"
    result = validate(tmp_path / "pilot.json", policy=EXAMPLE.with_name("policy.json"))
    assert result["policy"]["schema"] == "1.0"
    assert not result["pass"]
    assert "minimum_cases" in result["blockers"]
    assert "representative_cycles" in result["blockers"]


def test_research_score_cannot_pass_pilot(tmp_path: Path, pilot: dict[str, Any]):
    pilot["shadow"] = []
    cases = pilot["cases"]
    pilot["cases"] = cases[:2] + cases[-2:]
    for row in pilot["cases"]:
        row["five_minute_windows"] = 1
    assert not run(tmp_path, pilot)["pass"]
    report = validate(
        tmp_path / "pilot.json", policy=EXAMPLE.with_name("research-policy.json")
    )
    assert report["metrics_pass"]
    assert report["blockers"] == ["research_only"]
    assert not report["pass"]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("schema", "2.0"),
        ("mode", "unrecognized"),
        ("min_cases", 9),
        ("min_cases", True),
        ("min_feasible_per_mode", 2),
        ("min_five_minute_windows", 2),
        ("min_shadow_cycles", 1),
        ("max_median_error_percent", 10.1),
        ("max_overprediction_percent", 20.01),
        ("allow_synthetic", True),
    ],
)
def test_weaker_or_invalid_pilot_rules_rejected(tmp_path: Path, name: str, value: Any):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"schema": "1.0", "mode": "pilot", name: value}))
    with pytest.raises(ValueError):
        validate(EXAMPLE, policy=path)


def test_zero_percent_policy_enforced(tmp_path: Path):
    path = tmp_path / "rules.json"
    path.write_text(
        json.dumps(
            {
                "schema": "1.0",
                "mode": "pilot",
                "max_median_error_percent": 0,
                "max_overprediction_percent": 0,
            }
        )
    )
    report = validate(EXAMPLE, policy=path)
    assert report["blockers"] == [
        "worst_overprediction_within_limit",
        "median_error_within_limit",
        "synthetic_data",
    ]


def test_cli_policy_and_default_results(capsys: pytest.CaptureFixture[str]):
    from capacity.cli import main

    assert main(["validate", str(EXAMPLE)]) == 3
    assert json.loads(capsys.readouterr().out) == validate(EXAMPLE)
    policy = EXAMPLE.with_name("research-policy.json")
    assert main(["validate", str(EXAMPLE), "--policy", str(policy)]) == 3
    assert json.loads(capsys.readouterr().out) == validate(EXAMPLE, policy=policy)
