# Capacity modeling for cloud services

**Capacity modeling means estimating how many resources a service needs to handle the work you expect while staying fast and reliable.** You measure what one copy of the service can do, estimate the busiest period, then ask what happens if something fails.

[Run the example](#first-ten-minutes) · [Integrate with your project](#use-it-in-a-project) · [How the planner works](#how-the-planner-works) · [Research lab](#research-lab) · [Editable diagrams](#editable-excalidraw-diagrams)

Run the planner locally with Python or the command line. The Docker image starts the API by default. Use the [Docker command for JSON input and output](docs/integration.md#use-as-a-process-in-any-language) to run a calculation offline. If multiple applications need the same service, use the authenticated HTTP API. Each path accepts a single workload or a batch.

![Python, the CLI or Docker, and the authenticated HTTP API all use the same engine to validate inputs, size pods or workers and check limits. The result is one plan or an ordered batch report.](diagrams/architecture.png)

## What if checkout traffic doubles?

Imagine an online store that normally receives 600 checkout requests per second. A sale could bring **1,200 requests per second**. How many copies of the checkout service should be running when the sale starts?

Suppose the store runs 10 copies of the checkout service. We call each copy a **pod**. In a load test, one pod handles 100 requests per second within the store's response time and error targets. We leave 20% spare for surprises, so we plan for **80 requests per second per pod**.

![Traffic rises from 600 to 1,200 requests per second. Ten pods cover 800, leaving a gap of 400 that five more pods can cover.](diagrams/sale-peak.png)

Ten pods cover a normal day. For the sale, **1,200 ÷ 80 = 15 pods**. That answers the first question, assuming all 15 stay available.

### Why does the planner say 24?

The [checkout example](examples/http.json) adds a requirement. The store uses three **availability zones**, separate locations where the service runs. Checkout must still handle the sale if any one location goes offline.

1. The two remaining zones split the traffic evenly. Each gets **600 requests per second**.
2. Each needs **600 ÷ 80 = 7.5 pods**. Round up to **8** because a pod is a whole running copy.
3. Any zone could fail, so start with **8 in each of 3 zones = 24 pods**. After a failure, 16 remain.

![Before a failure, each of three zones serves 400 requests per second. After zone C fails, zones A and B each serve 600, or 75 per pod.](diagrams/zone-loss.png)

The calculation assumes traffic has finished moving to the surviving zones. It counts only pods already running when the failure starts. A failure test tells you what customers experience during the switch.

### What if the database can't keep up?

Each checkout request needs one database query. The example allows 1,600 queries per second. Try lowering `db_budget_qps` to **1,000** while keeping the same traffic.

![The 16 surviving pods can serve 1,280 requests per second, but the database can handle only 1,000 of the 1,200 queries per second needed.](diagrams/database-limit.png)

The planner still reports **24 pods**, but the status changes from `illustrative` to `infeasible`. The database falls short by 200 queries per second. Adding pods won't close that gap. You could reduce the queries each checkout needs or test a larger database.

## How the planner works

A **scenario** is a set of assumptions you want to test. Give the planner a traffic peak for a web service or a queue of jobs and a deadline for background workers. Python, the command line and the optional HTTP API all use the same [calculation](src/capacity/core.py).

![A scenario supplies demand, measured rates and limits. The engine sizes pods or workers, checks constraints and evidence, then returns a count, status, calculation, warnings and optional cost.](diagrams/planner-flow.png)

**Read the status alongside the count.** The original example is `illustrative` because its numbers are synthetic. It also warns that we haven't checked whether each zone has space for eight pods. [Learn how to interpret every status](docs/models.md#decisions-in-order-of-priority).

**[Development build 0.9.0.dev0](docs/release.md).** The sizing engine runs offline and never deploys or scales anything. The optional `capacity telemetry --endpoint` command queries Prometheus over the network. The worker model is experimental. A real deployment needs measurements, failure tests and owner approval.

## First ten minutes

With Python 3.12 and uv, clone the repository and run these commands. No cloud accounts or API keys are needed.

```sh
git clone https://github.com/kapildev333/capacity-modeling.git
cd capacity-modeling
uv sync --locked --extra api
source .venv/bin/activate
capacity plan examples/http.json --text
capacity plan examples/worker.json
python -m labs.failover
capacity dashboard
```

Open the printed loopback address. Pin the current plan, lower the database budget to 1,000 and inspect the failed limit. Switch to queue workers to explore deadlines. Stop with Ctrl-C. The [walkthrough](docs/platform.md) explains every step.

For a small installation in an existing Python environment, use `python -m pip install .` for the library and CLI or `python -m pip install '.[api]'` to add the service. The labs and local checks use the uv environment above.

| Try this | Expected result |
| --- | --- |
| Start with [http.json](examples/http.json) | `illustrative` · 24 pods, 16 survive a zone loss. |
| Set `db_budget_qps` to 1000 and rerun | `infeasible` · 24 pods, database short by 200 queries/s. |
| Set `skew_multiplier` to 1.2 on the original example | A 60/40 split after zone loss sends 720 requests/s to the busier zone. The plan rises to 9 per zone, 27 total. |
| Try [worker.json](examples/worker.json) | Eight workers handle 60 new jobs/s and clear 6,000 pending jobs in 300 seconds. |

## Research lab

| What would you like to try? | Local command |
| --- | --- |
| [Compare peak, outages, retries and rollout costs](docs/compare.md) | `capacity compare examples/extensions/compare.json` |
| [Estimate wait times with Erlang C](docs/simulation.md) | `capacity simulate examples/extensions/queue.json` |
| [Explore the risk of undersizing](docs/simulation.md) | `capacity simulate examples/extensions/risk.json` |
| [Simulate queues, timeouts and database contention](docs/simulation.md) | `capacity simulate examples/extensions/events.json` |
| [Load-test two local services](docs/benchmarks.md) | `python -m labs.benchmark --output runs/demo` |
| [Build a report and SQLite database](docs/platform.md#reproduce-the-research) | `python -m labs.reproduce runs/study-01` |
| [Find evidence and optionally use local AI](docs/platform.md#explore-local-evidence-with-optional-ai) | `capacity research "Little's law" docs/research.md` |
| [Compare Prometheus and OpenTelemetry](docs/evidence.md) | `python examples/evidence/compare_windows.py` |

Why did a fourth replica help at 90 requests/s only after the database pool changed? Investigate with the [worked experiment](docs/study.md), then open [labs/research.html](labs/research.html) in a local browser. The three offline exercises show the measured intervention, variability in queueing and the effect of parallel calls on tail risk.

- [Ten papers and six books](docs/research.md) with source links, reading locations, worked examples and limits.
- [AI-assisted research with Fable](docs/ai-research.md) with a reproducible 12-question evidence exercise, both model responses and the questions we had to rewrite.
- [Raw trials](labs/factorial.csv) and [negative controls](labs/control.csv). Reproduce locally with k6 via `python -m labs.factorial` and `python -m labs.factorial --control`.

## Use it in a project

With the CLI installed, run these commands from an existing project's root. Choose a new directory name. The starter leaves the rest of the project untouched.

```sh
capacity init capacity-kit
capacity doctor
capacity batch capacity-kit/project.json
```

### Why does the batch report two totals?

The [project example](examples/project.json) pairs checkout with a mail queue. Checkout needs **24 pods** to survive a zone failure. Mail receives 60 jobs per second and has five minutes to clear 6,000 waiting jobs. That adds 20 jobs per second. At 10 jobs per second per worker, the queue needs **8 workers**.

![The batch sizes checkout at three zones of eight pods each. Six workers cover incoming mail and two more clear the backlog. Both results are illustrative.](diagrams/batch.png)

Each workload keeps its own status, warnings and limits. A [batch](docs/batch.md) checks workloads independently. If checkout and mail share a database, check their combined query rate against its budget separately.

### Choose an integration

| Choose your integration | Start here |
| --- | --- |
| No server or language-specific SDK | [JSON pipes and offline Docker](docs/integration.md#use-as-a-process-in-any-language) |
| Python | [In-process function](docs/integration.md#connect-your-own-data) or [remote client](src/capacity/kit/README.md#choose-one-adapter) |
| Backend clients | [Node.js and TypeScript](src/capacity/kit/node/README.md) · [Go](src/capacity/kit/go/README.md) |
| Runnable HTTP examples | [Java](src/capacity/kit/java/README.md) · [.NET](src/capacity/kit/dotnet/README.md) · [curl](src/capacity/kit/README.md#choose-one-adapter) |
| Another language | [OpenAPI 3.1 specification](src/capacity/kit/openapi.json) · [Integration guide](docs/integration.md) |

The core package needs no web server. To add your own model, follow the [storage plugin tutorial](docs/extensions.md). The [validation policies](docs/evidence.md) keep exploratory scores separate from pilot checks.

```python
import json
from pathlib import Path

from capacity import plan

scenario = json.loads(Path("examples/http.json").read_text())
result = plan({**scenario, "unit_hour_usd": 0.04, "hours": 730})
print(result.status, result.total_units, result.cost_usd)  # illustrative 24 700.8
print(*result.warnings, sep="\n")
```

- **Python and CLI** · See [the model definitions](docs/models.md) for units, rounding, scope, costs, status precedence and dated replay. Pipe JSON to `capacity plan -` or emit contracts with `capacity schema scenario` and `capacity schema plan`.
- **HTTP and TypeScript** · Follow the [integration guide](docs/operations.md) to start a local server, fetch OpenAPI and test [the Node client](examples/client.ts). The CLI and API return the same plan format.
- **Learning** · Open the [notebook](labs/capacity.ipynb), follow the [load lab](docs/learning.md), then review the [interactive proposal](proposal.html) offline or read the [original PDF](output/pdf/capacity-modeling.pdf). The proposal is a design record. Its calculator covers the introductory HTTP example only.

## Check a plan before a pilot

A plan answers whether the supplied assumptions fit. A separate [pilot report](docs/evidence.md#check-a-pilot) checks predictions against measurements kept out of model tuning. Try the sample forecast, telemetry snapshot and pilot report from the repository root. Keep production inputs out of git.

```sh
capacity forecast examples/evidence/peaks.csv --launch-factor 1.25
capacity telemetry --snapshot examples/evidence/prometheus.json
capacity validate examples/evidence/pilot.json
```

The last command **intentionally exits 3**. The [sample report](examples/evidence/pilot.json) passes all 11 checks listed under `checks`, but all ten runs use synthetic data. The report flags `synthetic_data` as the blocker.

The diagram highlights two checks. The 10% error limit applies to the overall median (4.63%) and to each operating mode separately (4.55% in normal operation and 5.96% after zone loss).

![Five normal runs and five zone-loss runs give a median absolute percentage error of 4.63% and a worst overestimate of 7.44%. Both meet the thresholds, but synthetic data blocks the pilot.](diagrams/validation.png)

For a real pilot, record predictions before testing, collect independent measurements under normal operation and zone loss, then rerun validation. Review the raw runs with the service owner. **Neither a plan status nor a passing pilot report authorizes deployment.**

## Editable Excalidraw diagrams

Open any of these source files in Excalidraw to adapt the figures to your project.

- **System** · [Architecture](diagrams/architecture.excalidraw) · [From scenario to plan](diagrams/planner-flow.excalidraw)
- **Checkout** · [Sale peak](diagrams/sale-peak.excalidraw) · [Zone loss](diagrams/zone-loss.excalidraw) · [Database limit](diagrams/database-limit.excalidraw)
- **Project** · [Batch calculation](diagrams/batch.excalidraw) · [Pilot validation](diagrams/validation.excalidraw)

## Design and verification

The pure sizing functions live in [core.py](src/capacity/core.py). CLI and HTTP adapters call the same function. Collection and forecasting stay outside the solver. See the [comparison with Netflix's planner](docs/comparison.md).

```sh
scripts/check
scripts/smoke-container                           # Docker and Node 22.6+
python scripts/smoke_prometheus.py                # prometheus on PATH
python -m labs.measure > /tmp/capacity-curve.csv  # k6 on PATH
```

The [local review workflow](AGENTS.md) keeps GitHub Actions disabled. Local checks include a clean wheel install, execution of the notebook, static checks, coverage and interface compatibility. See the [runbook](docs/operations.md) before attempting a pilot.

## License

Released under the [MIT License](LICENSE). Free to use, change and share. Provided without warranty.
