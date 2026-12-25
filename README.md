# Capacity modeling for cloud services

Estimate the fleet needed to serve a peak, lose an availability zone or clear a backlog by a deadline. Every result includes the calculation, constraints, evidence status and an optional cost estimate. The planner is read-only. It runs offline unless you explicitly request a Prometheus query.

**Release 0.1.0 · Pilot candidate.** Local examples and experiments use synthetic workloads. A real fleet still needs calibration, failure testing and owner approval. No command deploys or scales anything.

![Three zones with eight pods each carry 1,200 requests per second before and after losing one zone](diagrams/zone-loss.png)

The primary planning path is the stateless HTTP model through Python or the CLI. It covers stable operation after rerouting. The worker model is experimental. Forecasts, Prometheus input and the HTTP server are optional integrations. All are tested locally. Qualification of one deployment does not validate another.

## First ten minutes

With Python 3.12 and uv, run these commands from a private checkout. No cloud accounts or API keys are needed.

```sh
uv sync --locked --extra api
source .venv/bin/activate
capacity plan examples/http.json --text
capacity plan examples/worker.json
python -m labs.failover
```

For a small installation in an existing Python environment, use `python -m pip install .` for the library and CLI or `python -m pip install '.[api]'` to add the service. The labs and local checks use the uv environment above.

| Try this | Expected result |
| --- | --- |
| Start with [http.json](examples/http.json) | 1,200 requests/s at 80 usable requests/s per pod needs 15 working pods. Any two of three zones must suffice, so deploy 8 per zone, 24 total. |
| Set `db_budget_qps` to 1000 | The API still needs 24 pods, but the plan is infeasible. The database is short by 200 queries/s. |
| Set `skew_multiplier` to 1.2 on the original example | A 60/40 split after zone loss increases the hottest zone's load. The plan rises to 9 per zone, 27 total. |
| Try [worker.json](examples/worker.json) | Eight workers handle 60 new jobs/s and clear 6,000 pending jobs in 300 seconds. |

## Research lab

Why did a fourth replica help at 90 requests/s only after the database pool changed? Investigate with the [worked experiment](docs/study.md), then open [labs/research.html](labs/research.html) in a local browser. The three offline exercises show the measured intervention, variability in queueing and the effect of parallel calls on tail risk.

- [Ten papers and six books](docs/research.md) with source links, reading locations, worked examples and limits.
- [AI-assisted research with Fable](docs/ai-research.md) with a reproducible 12-question evidence exercise, both model responses and the questions we had to rewrite.
- [Raw trials](labs/factorial.csv) and [negative controls](labs/control.csv). Reproduce locally with k6 via `python -m labs.factorial` and `python -m labs.factorial --control`.

## Use it in a project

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
- **Forecasting and evidence** · Use the [evidence guide](docs/evidence.md) for weekly forecasts, backtesting, classic Prometheus histograms and held-out pilot reports. Keep production inputs out of git.

```sh
capacity forecast examples/evidence/peaks.csv --launch-factor 1.25
capacity telemetry --snapshot examples/evidence/prometheus.json
capacity validate examples/evidence/pilot.json
```

The last command **intentionally exits 3**. The sample satisfies the numerical checks but uses synthetic data. A plan status describes the assumptions in one scenario. A pilot report evaluates independent measurements across scenarios. Neither authorizes deployment.

## Design and verification

The pure sizing functions live in [core.py](src/capacity/core.py). CLI and HTTP adapters call the same function. Collection and forecasting stay outside the solver. See the editable [architecture](diagrams/architecture.excalidraw), [zone loss](diagrams/zone-loss.excalidraw) and [validation](diagrams/validation.excalidraw) diagrams and the [comparison with Netflix's planner](docs/comparison.md).

```sh
scripts/check
scripts/smoke-container                           # Docker and Node 22.6+
python scripts/smoke_prometheus.py                # prometheus on PATH
python -m labs.measure > /tmp/capacity-curve.csv  # k6 on PATH
```

The [local review workflow](AGENTS.md) keeps GitHub Actions disabled. Local checks include a clean wheel install, execution of the notebook, static checks, coverage and interface compatibility. See the [runbook](docs/operations.md) before attempting a pilot.
