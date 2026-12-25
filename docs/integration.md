# Adopt the planner in an existing project

Pick a boundary you already operate. The planner does not read cloud configuration or change resources. It needs a scenario supplied by your service owner. Only use this private code and the generated examples within the authorized audience.

| Where the calculation runs | Interface | Needs a service? |
| --- | --- | --- |
| Python backend, job or notebook | `from capacity import plan, batch` | No |
| Any language that can launch a process | UTF-8 JSON over stdin and stdout | No |
| Existing CI agent with Docker | Isolated, network-disabled container | No |
| Backend with HTTP access | [Python](../src/capacity/client.py), [JS/TS](../src/capacity/kit/node/README.md) or [Go](../src/capacity/kit/go/README.md) client | Yes |
| JVM or .NET application | [Java transport](../src/capacity/kit/java/README.md) or [.NET example](../src/capacity/kit/dotnet/README.md) | Yes |
| Other backend or workflow engine | [OpenAPI 3.1](../src/capacity/kit/openapi.json) or a JSON POST | Yes |
| Browser or mobile app | Call your own backend, which owns the planner key | Yes for a remote planner |

## Create an integration folder

Install the package from the private checkout into a Python 3.12 environment. Skip this step if the CLI is installed already.

```sh
python -m pip install .
```

From your application's root, choose a **new** folder. The command creates no credentials, edits no existing files and never contacts the network.

```sh
capacity init capacity-kit
cd capacity-kit
capacity doctor
capacity plan http.json --text
capacity batch project.json
```

The folder contains client source, tests for Go and Node, Compose, OpenAPI, four JSON Schemas and runnable inputs. Use the [starter instructions](../src/capacity/kit/README.md) from the generated folder. Copy only the files needed by your application. Preserve the original revision, especially when copying a client without a package manager. Regenerate into a fresh directory to compare updates.

## Connect your own data

Start with a **single workload**. Preserve a stable request mix and resource shape. For a web endpoint, supply peak requests per second and a sustained per-pod rate that meets your latency and error targets. For background work, use jobs per second, pending jobs and the deadline. [Check units and limits](models.md) before mapping a metric.

```python
from capacity import plan


def estimate_checkout(peak: float, tested_rate: float, database_limit: float):
    return plan(
        {
            "schema": "1.0",
            "model": "http.v1",
            "peak_rps": peak,
            "tested_rps_per_pod": tested_rate,
            "usable_fraction": 0.8,
            "zones": 3,
            "zones_lost": 1,
            "db_budget_qps": database_limit,
            "queries_per_request": 1,
        }
    )


result = estimate_checkout(1200, 100, 1000)
print(result.total_units, result.status)  # 24 infeasible
```

The database falls short by 200 queries per second. Raising that budget alone still leaves the estimate unverified until you supply the missing measurement and limits. Set `queries_per_request` to zero only if the endpoint never calls the database.

For a project with multiple services, send a [batch](batch.md). For alternative configurations of one service, use [compare](compare.md). A Kafka consumer can use the worker model if the modeled jobs are interchangeable and the supplied slot budget reflects partition limits. A storage system with different physics needs a [custom Python model](extensions.md). Plugins stay in the host application. The public wire contract supports only the two built-in scenarios.

## Use as a process in any language

Start `capacity plan -` or `capacity batch -` with an argument array. Write one UTF-8 JSON object to stdin and close it. Read stdout as JSON on success. Keep stderr separate. Enforce your own execution timeout and never interpolate workload data into a shell command.

```sh
capacity batch - --require-feasible < project.json > result.json
```

The sample intentionally exits 3 and still emits the report. A process runner should retain that report. Exit 2 indicates an input or execution error. Exit 0 means calculation succeeded, or that the explicit feasibility gate passed if requested. A gate checks the supplied inputs only. Independent deployment approval remains separate.

For a host with Docker and no Python environment, build the image once from the planner checkout. Run the calculation from the application directory using the locally built image.

```sh
docker build -t capacity-modeling:0.9.0.dev0 .
docker run --rm -i --network none --read-only --cap-drop ALL \
  capacity-modeling:0.9.0.dev0 python -m capacity batch - < examples/project.json
```

The command above uses the checkout's example path. Substitute `capacity-kit/project.json` when running from your application's root. In a managed environment, pin the verified image digest.

## Connect to an existing API

Ask the service operator to supply the planner origin and key through your secret configuration. For a local test use the [Compose example](../src/capacity/kit/README.md#local-api) or the [API runbook](operations.md#start-locally). In a shell with both variables set, run `capacity doctor --remote`. This sends only built-in synthetic examples to the configured server. It checks exact agreement with the installed SDK for a normal scenario, a queue, a database shortfall and a batch. It never uploads local project files. A mismatch can mean client and server versions differ.

Send `Content-Type: application/json` and `Authorization: Bearer <secret>`. Use direct HTTPS to a trusted origin outside loopback. Disable redirects and keep credentials out of browser bundles. SDKs do not retry requests automatically. A request failure is distinct from an HTTP 200 plan with status `infeasible`.

The Node, Go, Java and .NET starter commands target single plans and return zero even for valid infeasible decisions. Use the Python client, curl or a generated binding for batches. The Python timeout limits each network operation and checks elapsed time between response chunks. Enforce a separate overall deadline in the calling job if needed.

Both POST routes return up to 100 validation errors in order on HTTP 422. Each field name is limited to 128 characters and each message to 256. If any text or errors are omitted, the response contains `"truncated": true` and the header `X-Validation-Errors-Truncated: true`. Earlier errors can hide problems in later workloads. Fix the reported errors and resubmit the entire manifest.

| Request | Response |
| --- | --- |
| `GET /healthz` | Liveness only |
| `GET /openapi.json` | Running server contract |
| `POST /v1/plans` | One plan with status, count, constraints, calculation and warnings |
| `POST /v1/batches` | Ordered named plans, totals by unit and status counts |

Use `capacity schema openapi` for a local copy of the reference specification. Tools that consume JSON Schema directly can use `capacity schema scenario`, `plan`, `manifest` and `batch`. The planner still checks cross-field rules after schema validation.

## Verify a change locally

Run `scripts/check` for the Python package, fresh wheel, starter generation and contract tests. Run `scripts/smoke-container` for the container and Node example. With the API extra, Node 22+, TypeScript 5.9, Go 1.22+, JDK 17+ and .NET SDK 8 on PATH, run `python scripts/check_clients.py`. This builds the generated examples in a temporary directory, starts a disposable loopback API, compares complete responses with Python, tests invalid input and authentication failures, and shuts the service down. Only maintainers verifying every adapter need the full toolchain.
