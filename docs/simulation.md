# Three ways to test a capacity assumption

Use these offline experiments before a load test. The outputs describe assumptions, calculations and limits. They do not grant a deployment decision or replace measurements.

```sh
capacity simulate examples/extensions/queue.json
capacity simulate examples/extensions/risk.json
capacity simulate examples/extensions/events.json
```

Python callers can pass the same JSON objects to `capacity.simulation.simulate`. Each file uses `schema` equal to `1.0` and a versioned `model`. The CLI also accepts `-` for standard input. Change one input, rerun the experiment and save both the configuration and the result.

## 1. Will requests wait?

The [queue example](../examples/extensions/queue.json) assumes Poisson arrivals, independent exponential service durations, one first-in-first-out queue of unlimited length and identical servers. It computes the Erlang C delay probability for this M/M/c queue.

With two servers processing ten requests/s each and ten arrivals/s, utilization is **50%**. One third of arrivals wait. The average wait is 33.33 ms. Adding the 100 ms mean service time gives a mean response time of 133.33 ms. The probability of **waiting** longer than 100 ms is about 12.26%. Service time is excluded from this last metric.

To check the math by hand, let `a = arrivals / service rate per server`, `ρ = a / server count` and `slack = server count × service rate per server − arrivals` in requests/s.

- Begin with `B = 1`. For each server number `n` from 1 through the server count, update `B = a × B / (n + a × B)`.
- The delay probability is `C = B / (1 − ρ + ρ × B)`. Mean waiting time in seconds is `C / slack`. The probability that the wait exceeds `t` seconds is `C × exp(−slack × t)`.
- At or above 100% utilization the engine returns `stable=false` and null stationary predictions. This avoids reporting a finite steady-state delay when work accumulates indefinitely.

## 2. How often would the fleet be too small?

The [Monte Carlo example](../examples/extensions/risk.json) uses **four fictional windows**. Replace them with comparable independent observations from the same workload profile. Each pair supplies both peak demand and measured throughput per pod. Pairing retains the association between busier periods and slower pods.

1. For each window the engine replaces `peak_rps` and `tested_rps_per_pod` in the HTTP scenario and reuses the built-in sizing logic.
2. Draw windows uniformly with replacement using the supplied seed. Each draw compares required pods with the candidate fleet, `pods_per_zone × zones`.
3. Compare the exact observed shortfall fraction with the simulated frequency. The example fleet of 24 pods is insufficient in one of four windows. With seed 1729 and 10,000 draws, the observed 25% becomes a simulated 25.41%. The nearest-rank 95th percentile is 30 pods.

For one-window risk the exact observed fraction is preferable to its noisy Monte Carlo estimate. Resampling illustrates variability under the empirical distribution. It cannot add independent evidence, model seasonality or reveal unseen extremes. This experiment measures **pod count shortfall only**. Check the database, placement, connection budgets and evidence separately for every candidate.

## 3. What happens during an overload?

The [discrete-event example](../examples/extensions/events.json) models the [lab service](../labs/service.py). A request queues for an application slot, performs application work and then retains its slot while waiting for and using a shared database slot. At the deadline, a request still in the system is cancelled and releases any held resources. A completion exactly at the deadline wins the tie. The simulator uses integer ticks for event times. The tick size represents the configured decimal durations and constant arrival spacing exactly, even for 700 requests/s (10/7 ms between arrivals). Sampled intervals are rounded to the nearest tick, with resolution of one femtosecond or finer.

- Choose constant interarrival times or Poisson arrivals. Choose constant or exponential service times. `app_ms` and `db_ms` are means in milliseconds. Set `db_ms` to zero to bypass the database.
- Each repetition starts empty. `warmup_requests` affect the queue but are excluded from the statistics. The solver follows all subsequent arrivals until completion or timeout. It reports the pooled mean, nearest-rank p50, p95 and p99, per-run means and timeout fraction. Timeouts contribute the full deadline to latency.
- Seeded experiments use a local random generator. Repetitions consume successive draws from that stream. The engine limits requests including warm-up to 200,000 across all repetitions. The deterministic example has no random draws.

### Check the offered load before reading the latency

The `offered_utilization` ratios compare demand for successful processing with the available capacity at each stage. The application slot stays busy throughout the database call.

- Application demand is `arrival_rps × (app_ms + db_ms) / (1000 × replicas)`. This minimum excludes time spent waiting to acquire a database slot.
- Database demand is `arrival_rps × db_ms / (1000 × db_slots)`. It is zero when the simulation bypasses the database.

For four replicas, two database slots and 20 ms of work at each stage, 90 requests/s offers 90% utilization at both stages. At 100 requests/s both reach 100%. Each stage then produces a warning even if a short, perfectly regular run finishes without timeouts. A ratio above 1 means the requested work exceeds the stage’s nominal capacity. Timeouts can cut work short, so actual busy time may be lower. A finite run cannot establish long-run stability, and ratios below 1 do not guarantee a latency target.

### Compare predictions with recorded results

The example offers 90 requests/s for 360 requests, with four application slots and two database slots. Each stage takes 20 ms. Predicted p95 is 40 ms with no failures. The [two measured trials](study.md#2-change-one-resource-at-a-time-within-each-comparison) had p95 values of 43.9 and 45.2 ms. Reducing the database pool to one slot pushes simulated p95 to the 300 ms deadline. The measured values were 302.5 and 302.4 ms. Real scheduling and transport add time.

The [regression test](../tests/test_simulation.py) replays the recorded request counts and checks whether p95 stayed within 200 ms and errors below 0.5%. It matches the qualitative verdicts for the 16 factorial and two control trials. These are retrospective checks on a synthetic lab. The simulator omits network overhead, retries, scaling, cache misses and host contention. Its timeout percentages are approximate.

### Compare against a separate analytic calculation

Set the database delay to zero, give two replicas exponential service with mean 100 ms and send Poisson arrivals at ten per second. With a long deadline this approximates the queue in the first exercise. The example below produces about 133 ms on average over 75,000 measured requests. Increase the warm-up and try several seeds before relying on any tolerance.

```python
import json
from pathlib import Path
from capacity.simulation import simulate

config = json.loads(Path("examples/extensions/events.json").read_text())
config.update(
    arrival_rps=10,
    replicas=2,
    db_ms=0,
    app_ms=100,
    arrival_process="poisson",
    service_process="exponential",
    timeout_ms=20000,
    warmup_requests=500,
    requests=15000,
    repetitions=5,
)
result = simulate(config)
print(result["mean_response_ms"], result["trial_means_ms"])
```
