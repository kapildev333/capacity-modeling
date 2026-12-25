# Comparing two sizing questions

We ran [Netflix Service Capacity Modeling](https://github.com/Netflix-Skunkworks/service-capacity-modeling) version 0.3.245 in an isolated Python environment with a read-only workload in us-east-1. The shared inputs were the two traffic rates. We left the Java model's workload and hardware defaults in place. The example in this repository supplies separate assumptions about measured pod throughput and zone failure.

| Reads/s | Netflix stateless Java, first regional option | This project's HTTP example |
| --- | --- | --- |
| 1,200 | 3 × m6a.large | 24 pods, 8 per zone |
| 1,500 | 3 × m6a.large | 30 pods, 10 per zone |

Instances and pods are different units. This experiment does not establish a conversion, accuracy ranking or price comparison. The Java result answers a hardware selection question. The HTTP model exposes the specific measured rate, reserve, dependency limits and zone policy behind the replica count. Keep hardware selection separate until a deployment can provide measured pod density and node placement constraints.

To reproduce, run `uv run --isolated --no-project --python 3.12 --with service-capacity-modeling==0.3.245 python` and evaluate the following.

```python
from service_capacity_modeling.capacity_planner import planner
from service_capacity_modeling.interface import (
    CapacityDesires,
    QueryPattern,
    certain_int,
)

for rps in (1200, 1500):
    workload = CapacityDesires(
        query_pattern=QueryPattern(
            estimated_read_per_second=certain_int(rps),
            estimated_write_per_second=certain_int(0),
        )
    )
    options = planner.plan_certain(
        "org.netflix.stateless-java", "us-east-1", workload, num_results=1
    )
    for p in options:
        print(
            rps,
            [(c.instance.name, c.count) for c in p.candidate_clusters.regional],
            p.candidate_clusters.total_annual_cost,
        )
```
