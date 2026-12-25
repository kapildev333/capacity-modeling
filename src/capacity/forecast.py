"""One-week demand forecasts and walk-forward checks on comparable peaks."""

import csv
import math
from datetime import date, timedelta
from fractions import Fraction
from io import StringIO
from pathlib import Path
from statistics import mean
from typing import Any


def _predict(window: list[float]) -> float:
    # Least-squares trend at week 5 on four equally spaced observations.
    # Preserve the highest recent peak if the trend is flat or negative.
    a, _b, c, d = window
    return max(
        *window, float(Fraction(str(d)) + (Fraction(str(c)) - Fraction(str(a))) / 2)
    )


def forecast(path: str | Path, *, launch_factor: float = 1.0) -> dict[str, Any]:
    """Forecast a peak count per second from four or more consecutive weeks."""
    if isinstance(launch_factor, bool) or not 1 <= launch_factor <= 1000:
        raise ValueError("launch_factor must be in [1, 1000]")
    peaks: list[float] = []
    weeks: list[date] = []
    with Path(path).open("rb") as source:
        raw = source.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("peak CSV exceeds 1 MiB")
    with StringIO(raw.decode("utf-8-sig"), newline="") as stream:
        rows = csv.reader(stream, strict=True)
        try:
            if next(rows, []) != ["week", "peak_rps"]:
                raise ValueError("expected CSV header week,peak_rps")
            for line, row in enumerate(rows, 2):
                try:
                    stamp, number = row
                    week, peak = date.fromisoformat(stamp), float(number)
                except ValueError as exc:
                    raise ValueError(f"expected date and rate on line {line}") from exc
                if stamp != week.isoformat() or (
                    weeks and week - weeks[-1] != timedelta(days=7)
                ):
                    raise ValueError(
                        f"expected consecutive weekly YYYY-MM-DD dates on line {line}"
                    )
                if not 0 <= peak <= 1e15:
                    raise ValueError(f"invalid peak_rps on line {line}")
                weeks.append(week)
                peaks.append(peak)
        except csv.Error as exc:
            raise ValueError("malformed weekly peak CSV") from exc
    if len(peaks) < 4:
        raise ValueError("at least four comparable weekly peaks are required")
    if weeks[-1] > date.max - timedelta(days=7):
        raise ValueError("forecast week exceeds the calendar range")
    backtest: list[dict[str, Any]] = []
    errors = []
    for i, actual in enumerate(peaks[4:], 4):
        predicted = _predict(peaks[i - 4 : i])
        errors.append(actual - predicted)
        backtest.append(
            {
                "week": weeks[i].isoformat(),
                "predicted_rps": predicted,
                "actual_rps": actual,
            }
        )
    baseline = _predict(peaks[-4:])
    return {
        "method": "four-week linear trend floored at the recent maximum",
        "week": (weeks[-1] + timedelta(days=7)).isoformat(),
        "baseline_rps": baseline,
        "launch_factor": launch_factor,
        "peak_rps": math.ceil(Fraction(str(baseline)) * Fraction(str(launch_factor))),
        "backtest": backtest,
        "mean_absolute_error_rps": mean(map(abs, errors)) if errors else None,
        "largest_underprediction_rps": max(0.0, max(errors)) if errors else None,
        "warnings": []
        if errors
        else ["A fifth week is needed to score the first prediction."],
    }
