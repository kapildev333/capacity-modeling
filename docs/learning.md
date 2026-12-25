# Capacity lab

Start with the [notebook](../labs/capacity.ipynb). Predict each answer before executing its cell. It uses the committed [synthetic load curve](../labs/curve.csv), [weekly peaks](../labs/peaks.csv) and example scenarios. The notebook runs offline after installation. From the checkout root, use a Python 3.12 environment with the API and development dependencies.

```sh
uv sync --locked --extra api
uv run --no-sync python - <<'PY'
import nbformat
from nbclient import NotebookClient
book = nbformat.read('labs/capacity.ipynb', as_version=4)
nbformat.validate(book)
NotebookClient(book, timeout=60).execute()
for cell in book.cells:
    for out in cell.get("outputs", []):
        print(out.get("text", ""), end="")
PY
```

Or open the notebook with your editor and select the project kernel. Work through these checks.

1. Predict **30 requests in flight** from a steady completion rate of 200/s and mean response time of 0.15 s. Compare the client estimate with the server gauge on a passing run. Little’s law uses means for the same observation boundary. A tail percentile cannot replace the mean.
2. In an M/M/1 system with service rate 10/s, raising arrivals from 8/s to 9/s doubles mean response time from 0.5 s to 1 s. At 10/s the steady-state formula stops applying. Compare the simulation with batches of four at the same average rate.
3. Predict the [load curve](#repeat-the-load-curve) and explain where adding a replica stops helping.
4. Size a **separate hypothetical** API. At 80 usable requests/s per pod, 1,200/s needs 15 working pods. Equal placement across three zones with any two carrying the load needs 24 deployed pods. Raising demand from 1,280/s to 1,281/s adds three pods. Price the reserve and replay the forecast one week at a time without peeking at later weeks.
5. Replace the API with workers. Each worker processes 10 jobs/s. Eight workers drain 6,000 jobs in 300 seconds while 60/s continue to arrive. Seven take twice as long.

## Choose a laboratory

The [two-service experiment](benchmarks.md) uses the Python environment alone. It supports a local quote service with a downstream catalog, or a loopback GET that you are authorized to load. Each run saves individual observations, a randomized schedule, repeated-window variance and metadata. The k6 exercise below isolates contention inside one process.

## Repeat the load curve

With k6 on PATH (recorded with k6 v2.4.0), run the following from the checkout. The default sweep takes about 90 seconds. Keep output separate from the committed sample.

```sh
uv run --no-sync python -m labs.measure > /tmp/curve.csv
uv run --no-sync python -m labs.measure --rates 20,25,30 --seconds 5 --repeats 3 > /tmp/custom.csv
uv run --no-sync python -m labs.measure --db-slots 2 > /tmp/two-slots.csv
uv run --no-sync python -m labs.measure --app-ms 30 --db-ms 15 > /tmp/slower-app.csv
```

Choose 1–10 distinct integer rates between 1 and 100 requests/s, 1–300 seconds per point and 1–3 repeats. The k6 script always uses the built-in service at one, two and three logical replicas. The full run schedules approximately three times the sum of your rates multiplied by seconds and repeats.

Each point starts a fresh loopback-only service on an ephemeral port. Each logical replica has a single in-flight processing slot. A job holds that slot for the application delay (20 ms) plus the database round trip (20 ms) and any database queueing. All replicas share a pool with one database slot by default. A 300 ms timeout covers queueing and service, after which the application returns HTTP 503. A cancelled job may already have consumed resources.

The optimistic throughput ceiling in requests/s is the smaller of the two expressions below.

```text
replicas × 1,000 / (app_ms + db_ms)
db_slots × 1,000 / db_ms
```

k6 starts a new iteration independently of earlier completions at each offered rate. Every iteration attempts exactly one HTTP GET. A point passes when client p95 is at most 200 ms and the error fraction is below 0.005. The runner rejects dropped iterations, counts differing from target × duration by more than one boundary iteration, and incomplete iterations. It exits nonzero for invalid runs or harness failures. An overload failure is a valid observation.

| Logical replicas | Ideal ceiling | 15/s | 35/s | 60/s |
|---|---:|---|---|---|
| 1 | 25/s | Pass | Fail | Fail |
| 2 | 50/s | Pass | Pass | Fail |
| 3 | 50/s | Pass | Pass | Fail |

Both four-second repetitions produced these outcomes. One replica passed at 15/s and failed at 35/s. A second replica brought 35/s into range. A third could not lift the shared database ceiling of 50/s. In a separate four-second check at 60/s with three replicas and two database slots, all 241 requests succeeded with p95 of 44.1 ms. Repeat with two slots to check the effect on your machine. Treat passing rates as sampled lower bounds under these conditions. A finer sweep would be needed to locate the boundary.

### Reading a row

- `target_rps` and `seconds` describe the scheduler. `sent` and `completed` count k6 HTTP requests and completed iterations, including errors. `error_fraction` is a proportion. `mean_ms` and `p95_ms` are client duration statistics.
- `observed_seconds` spans the first server entry through the final exit, including any drain period. `completed_rps` counts all completed iterations per observed second. `goodput_rps` counts only successful ones. Compare both during overload.
- `mean_active` integrates all active jobs, including waiters, over server time. `peak_active` is the maximum. `app_busy` and `db_busy` are occupied slot-seconds divided by available slot-seconds. The application count includes slots waiting for the database.

The test models contention with semaphores in a single process and shares one machine with the generator. It includes startup effects and does not certify generator headroom, replica isolation, network behavior or zone failover. The CSV is a teaching artifact. Never label these tests production evidence. For a pilot, warm up representative infrastructure, check generator saturation independently, collect three five-minute windows per step and test actual zone loss under the target traffic mix.

Further reading includes [MIT queueing notes](https://web.mit.edu/1.041/www/lectures/L8-queuing-models-2026sp.pdf), [k6 arrival models](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/open-vs-closed/) and [k6 dropped iterations](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/dropped-iterations/).

## Replay a zone loss without infrastructure

Run `uv run --no-sync python -m labs.failover`. This deterministic trace replays four one-second buckets for every possible single-zone failure. Each experiment starts with all zones available. It then removes the selected zone and compares balanced routing, a 60/40 traffic split and a separate 10% retry burst with balanced routing. Each bucket starts with an empty queue. Integer requests are distributed round-robin within each zone.

| Pods per zone | Event | Hottest pod | Interpretation |
|---|---|---:|---|
| 8 | Healthy | 50/s | 24 pods share 1,200/s |
| 8 | Zone lost | 75/s | 16 survivors stay within the 80/s budget |
| 8 | Uneven routing | 90/s | The hotter zone exceeds its total budget by 80/s |
| 8 | Retry burst | 83/s | 1,320/s exceeds the surviving budget by 40/s |
| 5 | Zone lost | 120/s | 10 survivors exceed their hypothetical 100/s tested rate by 200/s in total |

The excess columns sum positive differences per pod. Spare capacity in a cold zone cannot offset load routed to a hot zone. A reserve breach consumes safety margin. An overload exceeds the hypothetical tested rate. Neither measures dropped requests or latency. This exercise has no networking or real failover and cannot certify a deployment.

## Continue with research

Turn the plateau into a [controlled resource experiment](study.md), explore [the reading guide](research.md), then [evaluate an AI research answer](ai-research.md) against the same data.
