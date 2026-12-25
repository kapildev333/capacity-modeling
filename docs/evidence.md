# Working with evidence

Record the offered peak, averaging window, sustained duration, request mix, retry treatment, forecast horizon and build in the workload profile. Apply retries and growth exactly once. Derive the per-pod rate from the highest repeated SLO-passing steady rate without backlog growth divided by ready pods. Mark it as a lower bound unless the next step failed. Preserve one summary per steady rate. Never pool ramp steps. This pilot schema uses p95. A p99 contract needs its own evidence and validator before adoption.

Use the sample inputs from the repository root. They are synthetic. Every experiment needs its own profile tying together a build, request mix, machine type, routing policy and resource limits. Keep a record of the test date, raw measurements and configuration outside the planner. A new build or change of traffic mix can invalidate earlier measurements.

## Forecast next week's peak

```sh
capacity forecast examples/evidence/peaks.csv
capacity forecast examples/evidence/peaks.csv --launch-factor 1.25
```

Supply a UTF-8 CSV of at most 1 MiB with the header `week,peak_rps` and at least four consecutive weekly dates in increasing YYYY-MM-DD order. Use the same time zone and peak duration for each row, for example the busiest five-minute average of incoming requests per second in each week. Exclude incomplete weeks. When a weekly peak reflects throttling, measure offered demand at ingress instead of using the restricted throughput. Include retries once.

For the last four observations A, B, C and D the least-squares prediction at week five is D + (C − A) / 2. The estimate cannot drop below the largest of those four peaks. The optional launch multiplier from 1 through 1,000 affects only the upcoming week. This short trend cannot anticipate holidays or sudden workload changes.

The example gives a baseline of 1,190 requests/s. Multiplying by 1.25 and rounding up yields 1,488. For each completed fifth week the report compares the previous four weeks' prediction against its actual peak. The example's mean absolute error is 12.5 requests/s, with a maximum shortfall of 20. Review these errors before choosing a reserve. Exercises with exactly four weeks have no backtest yet.

To reuse the forecast with the HTTP model, copy just the peak into a scenario that represents the same workload.

```python
import json
from pathlib import Path

from capacity.core import plan
from capacity.forecast import forecast

scenario = json.loads(Path("examples/http.json").read_text())
scenario["peak_rps"] = forecast("examples/evidence/peaks.csv", launch_factor=1.25)[
    "peak_rps"
]
result = plan(scenario)
print(result.status, result.total_units)  # illustrative 30
```

## Inspect aggregate measurements

```sh
capacity telemetry --snapshot examples/evidence/prometheus.json
```

The sample reports 1,200 completed requests/s, a fraction of 0.0025 HTTP 5xx responses and an estimated p95 of 150 ms. The fixture was prepared from a five-minute example. Snapshots report a null window length because their query duration cannot be inferred from returned samples. It cannot establish the maximum sustained throughput of a pod. Use the service's SLO definition when deciding which errors count and compare completed traffic against the intended rate separately.

To collect a new window, supply the trusted Prometheus base URL and literal scrape job directly at the command line. The live collector requests a 300-second window. Plain HTTP is restricted to 127.0.0.1 or ::1 without credentials. Only the CLI collector makes these network calls. Use a read-only credential via `PROMETHEUS_TOKEN` in a protected environment with HTTPS. Never take the URL from scenario inputs. Redirects and proxy environment variables are disabled.

```sh
capacity telemetry --endpoint https://prometheus.example.org --job checkout
```

The collector sends two GET requests to `/api/v1/query` at the same Unix timestamp. Replace `checkout` with the job you want. To prepare a snapshot for offline replay, save the full JSON responses under `requests` and `buckets`, respectively, as in the fixture. The CLI prints the summary only.

```promql
sum by (code) (rate(http_requests_total{job="checkout"}[5m]))
sum by (le) (rate(http_request_duration_seconds_bucket{job="checkout"}[5m]))
```

Use three-digit `code` labels and a classic duration histogram in seconds with common positive boundaries across replicas. Configure matching recording rules if your metric names differ. Verify scrape coverage, freshness and identical bucket boundaries across all pods upstream. The evaluation timestamp alone cannot establish that each pod is reporting.

The collector checks for matching timestamps, complete vectors, monotonic cumulative buckets, and agreement between request rates and the +Inf count within 1%. The p95 estimate uses linear interpolation inside the cumulative bucket that includes 95% of requests. If it falls into the open-ended bucket the result is null with a warning. Add boundaries near the SLO to reduce interpolation error.

## Check a pilot

```sh
capacity validate examples/evidence/pilot.json
```

This example deliberately returns **exit 3**. Its numerical checks pass but the source is synthetic. Exit 2 means malformed input or a command error. Exit 0 means the submitted measurements meet the checks below. The tool cannot attest that runs were independent or observations authentic. Keep the report alongside raw runs and have the service owner review both before any rollout.

Use the structure of [pilot.json](../examples/evidence/pilot.json) to prepare a separate measured report. Freeze `planned_peak_rps` at the expected offered peak including retries before testing. Compare it with the HTTP plan’s `details.effective_rps`. Without that field, or without a valid, SLO-passing, predicted-feasible run at or above that peak in **each** mode, the report is blocked. The `peak_runs_by_mode` entries identify qualifying runs. Reviewers must independently confirm that the declared profile and peak match the actual plan.

The following thresholds are this project's initial pilot policy. In addition to the median gates, any single predicted ceiling more than 20% above its measured value blocks validation. The 20% limit is a conservative check on large outliers. It does not allow any missed target. A lower threshold may be appropriate for a tighter workload budget.

1. Freeze the workload profile, candidate fleet sizes, limits and predictions before collecting independent test windows. Keep all calibration runs out of the holdout. If you change the model after seeing a result, collect fresh holdouts. Set each attestation to true only after reviewing the records.
2. Run at least ten distinct cases with unique run IDs. Include at least three predicted-feasible cases each for normal operation and loss of a zone. In an isolated test environment, rehearse loss of each zone independently with scaling disabled. Record the minimum count of complete post-warm-up five-minute windows at any tested rate, total dropped iterations and whether the generator saturated. Require three windows per rate, zero drops and an unsaturated generator.
3. Compare predicted and measured **pre-reserve** fleet ceilings under identical conditions. Use the highest repeatedly passing offered rate and bracket the next failing step. The median of 100 × |predicted − measured| / measured must stay at or below 10% both overall and within each mode. Inspect the worst overprediction and the corresponding run, even if the median passes.
4. Record the separate target rate and the plan's original feasibility decision. Capture the worst p95 in milliseconds and worst error fraction at that target, including the failover transition. A feasible call above measured capacity, above the p95 limit or **at or above** the error fraction limit blocks the result. Require a predicted-feasible case in each mode. For the example limits, 200 ms passes and 0.5% errors fails.
5. Observe at least two distinct shadow peak cycles reaching the intended operating range. For each cycle supply the current and proposed policy's comparable USD cost, SLO misses and false alarms. Use a matched isolated replay to evaluate the proposed policy while production still runs its existing policy. The report sums the two policies separately. Any proposed-policy SLO miss blocks approval. Cost and false alarms require owner judgment.

The report lists missing checks in `blockers`. An unsupported workload, stale measurement, unknown dependency ceiling or unresolved operational issue still requires manual review. These tools never apply infrastructure changes.
