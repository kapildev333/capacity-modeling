# Reading a capacity plan

A plan estimates the **minimum running fleet for a specified workload**, subject to the assumptions below. Start with the [HTTP](../examples/http.json) or [worker](../examples/worker.json) example. The engine makes no requests, takes no cloud credentials and never changes resources.

```sh
capacity plan examples/http.json --text
capacity plan examples/worker.json
capacity schema scenario
capacity schema plan
```

The CLI emits JSON by default. Its exit code indicates whether the request was processed. **Check the returned status** before using the numbers. A valid request can describe an impossible deployment.

## Decisions in order of priority

| Status | Interpretation | Next action |
| --- | --- | --- |
| `infeasible` | A supplied resource limit is below the requirement. | Change demand, placement or the dependency. The unit count still describes how many units the unconstrained calculation requires. |
| `illustrative` | The evidence ID starts with `synthetic-` (case insensitive). | Replace the lab example with measured values. |
| `unverified` | Evidence is missing, expired, outside scope, or a required limit is unknown. | Inspect `warnings` and the `unknown` entries in `constraints`. Collect the missing data. |
| `feasible` | The supplied assumptions fit the declared test envelope and resource budgets. | Verify the behavior in staging and review pilot results with the service owner. |

No status authorizes a deployment. The planner never consults pilot reports. Match the measurement profile and effective peak to a separately passing report. Check the tested retry and routing conditions manually, since the measurement block cannot attest to those ranges. The solver checks consistency of supplied claims. It cannot authenticate a measurement, determine placement on live nodes or tell whether a load generator achieved its target. Retain the scenario and underlying measurements alongside the returned plan.

## HTTP replicas

Use `schema` = `1.0` and `model` = `http.v1`. A pod is one interchangeable instance with pinned resource limits. Set `tested_rps_per_pod` to a sustained throughput that passed both latency and error targets for this build and request mix. Use `usable_fraction` to reserve part of that throughput for uncertainty, for example `0.8` leaves 20% unused. Never enter a percentage such as 80.

| Quantity | How to compute it |
| --- | --- |
| Effective attempts per second | `peak_rps × retry_multiplier` |
| Planned rate per pod | `tested_rps_per_pod × usable_fraction` |
| Remaining zones | `zones − zones_lost` |
| Pods per zone | Round up `effective attempts × skew_multiplier / (remaining zones × planned rate per pod)` |
| Total pods | `pods per zone × zones` |
| Surviving pods | `pods per zone × remaining zones` |
| Surviving API capacity | `surviving pods × planned rate per pod / skew_multiplier` |
| Required database queries per second | `effective attempts × queries_per_request` |

Each multiplier defaults to 1. If the peak already includes retries, leave `retry_multiplier` at 1. If four original requests cause five attempts, use 1.25. Set `skew_multiplier` to the busiest surviving zone’s load divided by the average surviving zone’s load. For a 60/40 split this is 1.2. Skew changes sizing without increasing total database traffic.

Supply `pod_slots_per_zone` as the number of identical pods the smallest zone can support, including already running pods of this workload. Factor in actual scheduler constraints, quotas and capacity reserved for other workloads. Supply `db_budget_qps` as the database throughput available to this service during failure. If no request accesses the database, explicitly set `queries_per_request` to 0 to omit the database check. Its default is 1.

**Worked example.** At 1,200 requests/s and 80 planned requests/s per pod, 15 pods serve the peak. To remain available in any two of three equal zones, run eight in each zone. Of the 24 deployed replicas, 16 remain. Their API capacity is 1,280 requests/s under equal routing. A 1,000 QPS database budget at one query per request still fails by 200 QPS. More pods cannot fix that.

The model describes steady service after rerouting. Count only warm, ready pods with the tested resource shape. Give no credit for emergency scale-up. Equal deployment and linear scaling within the measured range are assumptions. Timed failure tests must cover the transition separately. An 8/8/7 layout can retain 15 pods but needs traffic proportional to pod counts. The solver chooses equal placement. With 8 per zone a 55/45 split after failure sends 82.5 requests/s to each hot pod. Set `skew_multiplier` to 1.1, which increases the plan to 27 pods.

For a database-backed service, specify both the configured maximum connections per replica (`db_pool_per_pod`) and the safe connections available to this fleet (`db_connection_budget`). Count all provisioned pods and reserve room for other clients, reconnects and deployment surges outside that budget. A 24-pod fleet with four connections per pod needs 96 connections even if query throughput fits. Missing pool evidence prevents a measured plan from being feasible. An explicitly zero pool represents no direct connections. The model assumes fixed pools. It excludes startup delay, cold caches and changes in downstream latency. A zero peak returns zero required replicas. Apply any minimum warm fleet separately.

## Queue workers

Use `model` = `worker.v1` and the same schema. Supply an integer `backlog_jobs` and a positive deadline in `drain_seconds`. Measure `usable_jobs_s_per_worker` after any reserves, accounting for retry and job-size mix. Use `worker_slots` for the maximum concurrent workers the deployment can host.

1. Add `backlog_jobs / drain_seconds` to `arrival_jobs_s`.
2. Divide the result by `usable_jobs_s_per_worker` and round up.
3. Divide the backlog by the remaining throughput after new arrivals. For zero backlog the drain time is zero.

With 60 arrivals/s, 6,000 queued jobs, a 300-second deadline and 10 jobs/s per worker, the target is 80 jobs/s. Eight workers clear the backlog in 300 seconds. Seven take 600 seconds. This is a continuous flow estimate for independent jobs and constant arrival and service rates. At the exact boundary, any burst or slow job can miss the target. Replay a representative trace before committing to a deadline. Apply zone resilience separately for worker pools.

## Replaying a measured scenario

The following **fictional** example shows the operator assertions needed to check scope. Run it from the repository root.

```python
import json
from datetime import date
from pathlib import Path
from capacity import plan

request = json.loads(Path("examples/http.json").read_text())
request.update(
    evidence="load-run-130",
    profile="search-v3-2cpu-warm-95r5w",
    pod_slots_per_zone=8,
    db_pool_per_pod=4,
    db_connection_budget=96,
    measurement={
        "model": "http.v1",
        "profile": "search-v3-2cpu-warm-95r5w",
        "measured_on": "2026-04-01",
        "expires_on": "2026-05-01",
        "max_rate_per_unit": 100,
        "max_total_units": 24,
        "zones_tested": 3,
        "zones_lost_tested": 1,
    },
)
assert plan(request, as_of=date(2026, 5, 1)).status == "feasible"
assert plan(request, as_of=date(2026, 5, 2)).status == "unverified"
```

- `evidence` identifies the stored run. `profile` is a versioned label for the service build, resource limits, traffic mix, SLOs and deployment conditions. Update it whenever those change. It must match the profile on the measurement.
- Use a calendar date in UTC for the test and the final day it remains valid. Both endpoints are inclusive. The library defaults to the current UTC date when checking measurements. Pass `as_of` or CLI `--as-of YYYY-MM-DD` to reproduce a past decision. The result’s `evaluated_on` is null when no measurement was supplied.
- `max_rate_per_unit` bounds tested HTTP requests/s per pod **before** reserves or usable jobs/s per worker **after** reserves. `max_total_units` bounds the whole tested fleet. Declare only a range that performed acceptably at smaller sizes too.
- For HTTP, match the tested zone count and keep the number of unavailable zones at or below the tested loss. Omit the zone fields for workers.

## Cost, precision and limits

Optional `unit_hour_usd` multiplies total deployed units and `hours` (default 730). The output is a flat per-unit estimate in USD. HTTP details include the peak-only count before placement, skew and failure allowances, extra pods and their cost at the same price and duration. An absent price yields null, a free unit costs zero. At $0.04 per hour, 24 replicas cost $700.80 for 730 hours and 15 cost $438. The $262.80 difference is the monthly cost of the modeled redundancy. Retain the price date and provider with the inputs. Shared nodes, storage, egress and discounts require separate accounting.

For sizing and comparisons, the solver takes exact ratios of the decimal representations of parsed numbers. Reported rates and costs are floating point. Keep inputs within ordinary JSON precision. Both models reject unknown fields, boolean counts, numeric strings, nonfinite rates and unsupported versions. Inspect the generated schema for numeric bounds. Cross-field rules such as leaving at least one live zone are checked at runtime.

## Extending the engine

Add a typed input contract with a new literal model name, register it in the `Scenario` discriminated union and add its detail type to `Plan`. Keep the solver pure. Wire the new scope checks and solver into `plan`. Add hand-calculated examples, boundary tests, rejection tests, and CLI and API round trips. Regenerate the published schemas. Keep incompatible changes behind a new version so prior scenarios remain reproducible.
