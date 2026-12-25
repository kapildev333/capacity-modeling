# Connect a service

This folder can live inside an existing backend or beside your infrastructure code. Start with `http.json` for web traffic, `worker.json` for queues or `project.json` for an ordered batch. The examples describe synthetic workloads. The project file contains its own copies of the scenarios.

## Offline, with the Python package installed

```sh
capacity doctor
capacity plan http.json --text
capacity plan - < worker.json
capacity batch project.json
```

Expect 24 pods, eight workers and two illustrative results. A valid calculation can still describe an infeasible plan. For an automated check, run `capacity batch project.json --require-feasible`. This example deliberately returns 3. Exit 2 means invalid input or a failed request. Keep gate failures separate from execution errors.

## Local API

Use an existing trusted service, or start the private image built from the planner checkout with `docker build -t capacity-modeling:0.9.0.dev0 .`. The Compose file never pulls a planner image. Use a free loopback port 8000. In this folder use a temporary key and keep it in this shell.

```sh
export CAPACITY_URL=http://127.0.0.1:8000
export CAPACITY_API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker compose up -d --wait
capacity doctor --remote
```

The diagnostic needs the Python package. Your application can also use the API directly without Python, Docker or the planner repository once a trusted operator hosts it. Supply a dedicated HTTPS origin and key to the backend through trusted configuration. Never put the key in frontend code, request data or version control.

## Choose one adapter

Run each example from this directory, using only the runtime you already have.

The Node, Go, Java and .NET examples send one scenario to `POST /v1/plans`. Use the Python client, curl example or generated OpenAPI binding for batches. All four command adapters exit zero on a valid infeasible decision. Always inspect the returned status.

| Stack | Command |
| --- | --- |
| Node.js 22+ and TypeScript | `node node/plan.mjs < http.json` |
| Go 1.22+ | `(cd go && go run ./cmd/plan < ../worker.json)` |
| Java 17+ | `java java/Plan.java < http.json` |
| .NET 8 | `dotnet run --project dotnet/Plan.csproj < worker.json` |
| Other HTTP consumers | Import `openapi.json` locally or use the request below |

See the [Node](node/README.md), [Go](go/README.md), [Java](java/README.md) and [.NET](dotnet/README.md) guides. Java is a raw transport example. Check responses before using any counts.

```sh
printf 'Authorization: Bearer %s\n' "$CAPACITY_API_KEY" | curl -q --noproxy '*' \
  --fail --silent --show-error --max-time 5 --header @- \
  --header 'Content-Type: application/json' --data-binary @project.json \
  "$CAPACITY_URL/v1/batches"
```

For Python backends using the installed planner package, the client validates responses and reuses connections.

```python
import json
from pathlib import Path

from capacity.client import Client

with Client.from_env() as client:
    report = client.batch(json.loads(Path("project.json").read_text()))
    for item in report.workloads:
        print(item.name, item.plan.status, item.plan.total_units, item.plan.unit)
```

## Read the contract

- POST one UTF-8 JSON scenario to `/v1/plans` (32 KiB) or 1–100 named, independent workloads to `/v1/batches` (1 MiB). The HTTP API evaluates evidence on the current UTC day.
- `schemas/scenario.json` and `schemas/manifest.json` describe inputs. `schemas/plan.json` and `schemas/batch.json` describe responses. Cross-field checks run in the planner.
- Inspect `status` and `warnings` after HTTP 200. An illustrative example, unverified evidence or an infeasible plan requires further work. Even `feasible` requires a separate pilot. Batch totals assume separate resource budgets. Keep pod and worker totals separate.
- Treat HTTP 401 as a credential issue. Check encoding and field values on 400, 413, 415 and 422. Do not forward responses containing workload data to public logs.
- If you started Compose, stop it with `docker compose down` and run `unset CAPACITY_API_KEY CAPACITY_URL`. Keep this starter within the repository's authorized audience.
