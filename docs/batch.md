# Plan a project in one request

Use a batch when several workloads need capacity estimates at the same time. Keep alternative designs for one service in a [comparison](compare.md) so they do not inflate project totals.

From the checkout, run the [project example](../examples/project.json).

```sh
capacity batch examples/project.json
capacity batch examples/project.json --as-of 2026-04-30 --require-feasible
```

The first command prints one JSON report. The second checks measurements on a historical date and **exits 3** for the synthetic example. By default, a valid calculation exits 0 regardless of its planning status. Both modes reject invalid input with exit 2. With `--require-feasible`, the CLI still prints the full report when any status prevents a successful exit.

## Create a manifest

Use one UTF-8 JSON object of up to 1 MiB for the CLI or API. Include `schema` equal to `"1.0"` and an ordered `workloads` array with 1–100 entries. Each entry has a unique, case-sensitive `name` and an inline `scenario` following the existing [HTTP or worker contract](models.md). Names can contain up to 128 characters. Start with a letter or digit. No model imports or external file references are resolved. A duplicate name, unknown field or invalid scenario rejects the entire manifest before planning starts.

For example, combine the two teaching scenarios in Python without starting a server.

```python
import json
from datetime import date
from pathlib import Path
from capacity import batch

manifest = {
    "schema": "1.0",
    "workloads": [
        {
            "name": "checkout",
            "scenario": json.loads(Path("examples/http.json").read_text()),
        },
        {
            "name": "mail",
            "scenario": json.loads(Path("examples/worker.json").read_text()),
        },
    ],
}
report = batch(manifest, as_of=date(2026, 4, 30))
print(report["total_units"])  # {'pod': 24, 'worker': 8}
for entry in report["workloads"]:
    result = entry["plan"]
    print(entry["name"], result["status"], result["total_units"], result["unit"])
```

The same function accepts a validated `Manifest` object. Generate input and output JSON Schemas with `Manifest.model_json_schema()` and `BatchResult.model_json_schema(mode="serialization")` from `capacity`. Run the planner to check cross-field rules such as uniqueness of workload names.

## Call the API

After [starting the service](operations.md), send an authenticated `POST /v1/batches` with the same JSON body. This example reads the key from the environment. Use HTTPS beyond loopback.

```python
import os
from pathlib import Path
import httpx

response = httpx.post(
    "http://127.0.0.1:8000/v1/batches",
    headers={
        "Authorization": "Bearer " + os.environ["CAPACITY_API_KEY"],
        "Content-Type": "application/json",
    },
    content=Path("examples/project.json").read_bytes(),
    trust_env=False,
)
response.raise_for_status()
print(response.json()["status_counts"])
```

HTTP 200 means the report was calculated. For a local check, inspect `all_feasible`. The API uses the current UTC day for every measurement. The Python and CLI replay options let you evaluate a prior date. If no workload supplies a measurement, `evaluated_on` is null.

## Interpret the report

- `workloads` preserves input order. Each entry contains its name and full plan, including evidence, constraints, assumptions and warnings.
- `status_counts` separates `illustrative` synthetic inputs, `unverified` evidence gaps, `infeasible` constraint failures and `feasible` plans. A known shortfall takes precedence even for synthetic data.
- `total_units` reports pods and workers separately. Counts include every requested workload, even those that cannot be placed. Use a lossless JSON parser for integer totals beyond the safe integer range of your language.
- `total_cost_usd` adds modeled costs only if every workload supplies a price and all periods match. Otherwise it is null. Individual estimates remain available. A zero price is valid. `hours` is null for mixed periods.
- `all_feasible` is true only if every plan is feasible in isolation. It does not authorize deployment. For example, two services each needing 80 of the same 100 database connections would exceed the shared limit together. Assign separate budgets before running a batch, then verify combined load, placement and [pilot evidence](evidence.md) independently.
