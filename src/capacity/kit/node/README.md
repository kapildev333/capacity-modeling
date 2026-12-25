# Node.js planner client

Use Node.js 22 or later in a trusted server process. This folder has no package dependencies. Keep the API key on the server and out of browser bundles, URLs, code and shell history. Have your launcher inject `CAPACITY_API_KEY` from the same secret as the planner.

## Run from this directory

```sh
node --test client.test.mjs
export CAPACITY_URL=http://127.0.0.1:8000
node plan.mjs <<'JSON'
{
  "schema": "1.0",
  "model": "worker.v1",
  "arrival_jobs_s": 60,
  "backlog_jobs": 6000,
  "drain_seconds": 300,
  "usable_jobs_s_per_worker": 10,
  "worker_slots": 7
}
JSON
```

Expect a JSON plan on stdout with `total_units` equal to 8 and `status` equal to `infeasible`. The workload needs eight workers and only seven slots are available. The command succeeds because the service returned a valid planning decision. Handle that decision in your application. An input, transport or protocol failure produces a sanitized message on stderr and exits with code 1.

## Embed in a backend

Copy `client.mjs` and `client.d.mts` together. The declaration file supplies TypeScript types automatically with NodeNext module resolution in an ES module project. Use Node.js typings in TypeScript projects.

```js
import { plan, CapacityError } from "./client.mjs";

const controller = new AbortController();
// Call controller.abort() when the originating job is cancelled.
try {
  const result = await plan({
    schema: "1.0", model: "http.v1", peak_rps: 1200,
    tested_rps_per_pod: 100, usable_fraction: 0.8, zones: 3, zones_lost: 1,
    db_budget_qps: 1600, queries_per_request: 1, evidence: "synthetic-example",
  }, { timeoutMs: 5000, signal: controller.signal });
  console.log(result.status, result.total_units, result.details.surviving_pods);
  for (const warning of result.warnings) console.warn(warning);
} catch (error) {
  if (!(error instanceof CapacityError)) throw error;
  console.error(error.code, error.status, error.message);
}
```

The example returns an illustrative plan with 24 pods and 16 survivors. Inspect `constraints`, `trace` and `warnings` before using a result. Even a feasible plan needs separate pilot validation.

## Contract and limits

- `plan(scenario, options?)` accepts a v1 scenario object or raw JSON string. Raw strings preserve duplicate keys for the service to reject. The service validates scenario fields and units.
- `options.url` overrides `CAPACITY_URL`, which defaults to `http://127.0.0.1:8000`. Configure a trusted HTTPS origin or literal IPv4 loopback HTTP origin. Use no path, credentials, query or fragment. Keep the origin under operator control. The client appends `/v1/plans`, sends one direct POST and follows no redirects.
- `options.apiKey` overrides `CAPACITY_API_KEY`. Use at least 32 printable ASCII characters without spaces, including at least eight distinct characters.
- `options.timeoutMs` defaults to 5,000 and accepts integers from 1 to 120,000. Supply an optional `AbortSignal` via `options.signal`. There are no automatic retries or environment proxies.
- Requests are limited to 32 KiB and uncompressed JSON responses to 256 KiB. The client checks the response model, version, status, units, details, constraints and warnings. Keep transport debugging disabled when using secrets.
- `CapacityError.code` is one of `input`, `config`, `network`, `aborted`, `timeout`, `http` or `response`. For `http`, `status` holds the HTTP status number. Error messages omit server bodies and credentials.
