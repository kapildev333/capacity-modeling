"""Cross-check one synthetic OTLP export against an equivalent Prometheus query."""

import math
from pathlib import Path

from capacity.otel import read_otel
from capacity.telemetry import read_snapshot


def main() -> None:
    root = Path(__file__).parent
    otel = read_otel(root / "otel.json", service="checkout")
    prom = read_snapshot(root / "prometheus.json")
    # The fixture queries have a known five-minute range. Prometheus instant
    # vectors do not carry the range, so verify it separately on real exports.
    if (
        otel["evaluation_unix"] != prom["evaluation_unix"]
        or otel["window_seconds"] != 300
    ):
        raise ValueError("the exported windows do not match")
    for field in ("throughput_rps", "error_fraction", "p95_ms"):
        left, right = otel[field], prom[field]
        if left is None or right is None:
            raise ValueError(f"no usable estimate for {field}")
        if not math.isclose(left, right, rel_tol=1e-6):
            raise ValueError(f"review mismatched {field} observations")
        print(f"{field} = {left}")
    print(
        "The two windows agree. Repeat across all test loads before estimating capacity."
    )


if __name__ == "__main__":
    main()
