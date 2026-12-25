from pathlib import Path

import pytest

from capacity.forecast import forecast


def test_peak_prediction_and_frozen_backtests():
    result = forecast("examples/evidence/peaks.csv", launch_factor=1.25)
    assert result["week"] == "2026-03-02"
    assert result["peak_rps"] == 1488
    assert result["baseline_rps"] == 1190
    assert result["mean_absolute_error_rps"] == 12.5
    assert result["largest_underprediction_rps"] == 20
    assert result["backtest"][0] == {
        "week": "2026-02-02",
        "predicted_rps": 1040,
        "actual_rps": 1060,
    }


def test_four_weeks_do_not_imply_a_backtest(tmp_path: Path):
    path = tmp_path / "new.csv"
    path.write_text(
        "week,peak_rps\n2026-01-01,100\n2026-01-08,80\n2026-01-15,40\n2026-01-22,0\n"
    )
    result = forecast(path, launch_factor=1.1)
    assert result["peak_rps"] == 110
    assert result["warnings"]
    assert result["mean_absolute_error_rps"] is None
    assert not result["backtest"]


@pytest.mark.parametrize(
    "data",
    [
        "",
        "week,peak_rps\n2026-01-01,100\n",
        "week,peak_rps\n2026-01-01,100\n2026-01-09,30\n",
        "week,peak_rps\n2026-01-01,NaN\n",
        "week,peak_rps\n2026-01-01,-20\n",
        "week,peak_rps\nxx,40\n",
        'week,peak_rps\n"unfinished',
    ],
)
def test_invalid_csv(tmp_path: Path, data: str):
    path = tmp_path / "bad.csv"
    path.write_text(data)
    with pytest.raises(ValueError):
        forecast(path)


@pytest.mark.parametrize("factor", [float("nan"), 0.9, True])
def test_invalid_launch_factor(factor: float):
    with pytest.raises(ValueError, match="launch_factor"):
        forecast("examples/evidence/peaks.csv", launch_factor=factor)


def test_next_week_out_of_range(tmp_path: Path):
    path = tmp_path / "end.csv"
    path.write_text(
        "week,peak_rps\n9999-12-10,100\n9999-12-17,100\n9999-12-24,100\n9999-12-31,100\n"
    )
    with pytest.raises(ValueError, match="calendar"):
        forecast(path)


def test_bounded_csv(tmp_path: Path):
    path = tmp_path / "large.csv"
    path.write_bytes(b" " * (1024 * 1024 + 1))
    with pytest.raises(ValueError, match="1 MiB"):
        forecast(path)
