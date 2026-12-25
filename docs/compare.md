# Compare a sale peak, a zone outage and a rollout

How many copies of checkout should already be running, and can the cluster fit temporary copies during a release? Run the [six worked cases](../examples/extensions/compare.json) from the project root.

```sh
capacity compare examples/extensions/compare.json
```

Pass `--as-of 2026-04-30` to replay evidence validity on one date across the whole matrix. Python callers can use `compare(matrix, as_of=date(2026, 4, 30))` after importing `date` from `datetime`. Without a date, all cases use the same UTC day. The report includes `evaluated_on` when at least one case supplies a measurement. The synthetic example has no measurement, so that field is null. A historical result does not establish that the evidence remains current.

The first row is the baseline. Each case includes a complete [HTTP scenario](models.md). Settings do not carry over from a previous row. Use 2–32 unique names, the same workload `profile` and the same cost period throughout. Separate files keep unrelated workloads and worker counts out of the comparison.

| Case | What changes | Warm pods | Extra pods vs. peak | Extra cost over 730 hours |
| --- | --- | ---: | ---: | ---: |
| Peak | 1,200 requests/s across three zones | 15 | 0 | $0 |
| Zone loss | Any two zones must serve the peak | 24 | 9 | $262.80 |
| Uneven routing | Surviving zones split traffic 60/40 | 27 | 12 | $350.40 |
| Retries | Even split, 25% more attempts after failure | 30 | 15 | $438 |
| Database limit | Same traffic as zone loss, only 1,000 queries/s available | 24 | 9 | $262.80 |
| Rollout | Retry case plus one temporary pod per zone | 30 | 15 | $438 |

A **warm pod** is already running and available. `warm_status`, `warm_constraints` and `warnings` come from the same calculation as `capacity plan`. The database limit case is infeasible even with enough pods. Check both throughput and slot constraints. If a price is missing, the corresponding cost difference is null.

**Rollout overlap** is a separate static check. Set a nonnegative integer `surge_per_zone` on a case, default zero. The last row needs 10 warm pods plus one extra per zone. The overlap requires 11 slots per zone against 10 available, and 33 pods × 4 pooled connections = 132 connections against a budget of 120. Both checks fail. A missing budget returns `unknown`. The extra pods earn no serving credit and temporary charges are excluded from warm cost.

For a positive surge, read `rollout_warnings` alongside `warm_status`. A warm fleet can pass while the temporary pods exceed a budget or a limit remains unverified. Each failed or unknown rollout check has a separate warning. With three extra pods per zone, the last case needs 39 pods, 13 slots per zone and 156 database connections. Setting surge to zero leaves only warm-fleet warnings.

This overlap assumes all zones are present during release and each holds its full target plus surge. It does not predict readiness, startup time, traffic movement or simultaneous failure during a rollout. Test those transitions separately.

```python
import json
from pathlib import Path
from capacity.compare import compare

matrix = json.loads(Path("examples/extensions/compare.json").read_text())
for row in compare(matrix)["rows"]:
    print(row["name"], row["warm_pods"], row["warm_status"], row["rollout"])
    for message in row["rollout_warnings"]:
        print(message)
```
