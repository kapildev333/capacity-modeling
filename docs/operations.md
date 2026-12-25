# Integration and pilot runbook

## Start locally

Use the virtual environment from the [quick start](../README.md). Generate a fresh token for this session. Send it through the environment, never a query parameter. The service refuses to start without at least 32 printable ASCII characters without spaces and eight distinct characters. This rejects common placeholders. Always generate a random secret.

```sh
export CAPACITY_API_KEY="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
uvicorn capacity.api:create_app --factory --host 127.0.0.1 --port 8000 --limit-concurrency 64 --no-access-log
```

For Docker, use the same key and run this instead of uvicorn.

```sh
docker build -t capacity-modeling:0.9.0.dev0 .
docker run --rm -d --name capacity-demo -e CAPACITY_API_KEY \
  -p 127.0.0.1:8000:8000 --read-only --cap-drop ALL --security-opt no-new-privileges \
  --memory 256m --cpus 1 capacity-modeling:0.9.0.dev0
```

Run the following from a shell with the same token. To stop the demo, run `docker stop capacity-demo` or interrupt uvicorn, then unset the token. The service stores no requests.

```sh
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/openapi.json > /tmp/capacity-openapi.json
printf 'Authorization: Bearer %s\n' "$CAPACITY_API_KEY" | \
  curl -fsS -H @- -H 'Content-Type: application/json' --data-binary @examples/http.json \
  http://127.0.0.1:8000/v1/plans
node --experimental-strip-types examples/client.ts examples/worker.json
```

The Node example supports `CAPACITY_URL` for a trusted HTTPS server. Keep the key scoped to that server. Serve a separate instance and credential per trust boundary. This is a single-tenant service. Never expose the development listener or share its token among unrelated tenants.

## Contract and error handling

Send one uncompressed UTF-8 JSON object. `POST /v1/plans` accepts one scenario up to 32 KiB. `POST /v1/batches` accepts a [manifest](batch.md) up to 1 MiB and 100 workloads. Both require the same bearer authentication. Size the gateway limits for each route. Liveness and the OpenAPI description are public on the listener. Static examples are tested against the [request](../contracts/v1/scenario.json) and [result](../contracts/v1/plan.json) schemas. Changes to either snapshot require an explicit compatibility review. Cross-field rules such as leaving at least one live zone run in the Python validator. The result schemas are closed. Even adding an optional response field requires a new schema version and a compatibility path for existing clients. The OpenAPI info version tracks the wire contract independently of the package version. A breaking change requires a new major schema, endpoint or model identifier, plus overlap and replay tests for existing consumers.

| HTTP | Meaning |
| --- | --- |
| 200 | Calculation completed. Branch on `status` and inspect warnings, evidence and limits. |
| 400 / 422 | Invalid JSON or invalid scenario. Fix the request before retrying. |
| 401 | Missing or invalid token. Check the credential source. |
| 413 / 415 | Reduce the payload or send uncompressed application/json. |
| 503 | Capacity limit or unavailable service. Use a bounded retry with jitter, then switch to manual review. |

CLI exit codes are 0 for a successful calculation or passing pilot report, 2 for invalid input or retrieval failure and 3 for a blocked pilot or failed explicit feasibility check. A successful calculation can be infeasible. Use `--require-feasible` on `capacity plan` or `capacity batch` to retain the report and exit 3 for any status other than feasible. Preserve the request, response, date, source revision and evidence ID in the operator's access-controlled records. The planner accepts operator assertions and cannot verify their authenticity.

## Operate and roll back

1. Build from a reviewed commit. Pin the resulting image digest and retain the last known good digest. The container runs as UID 10001 and uses hashed dependencies. After editing dependencies regenerate the export with `uv export --locked --extra api --no-dev --no-emit-project --no-header -o requirements-api.txt`. Review lock changes, run `scripts/check`, `scripts/smoke-container` and `pip-audit --disable-pip --no-deps -r requirements-api.txt` locally.
2. Use a private network, a secret manager and a TLS gateway. Set connection and request deadlines, rate limits and per-client access at that gateway. Rotate a token by switching traffic to a separately tested instance with a new secret. The API reads no infrastructure credentials. Keep Prometheus credentials with the CLI collector.
3. Watch gateway error rates, latency, authorization failures, CPU and memory. The service logs model, decision status and fleet size on successful calculations without request bodies. Restrict access to these logs. Track proportions of unverified plans and actual versus predicted ceilings by workload profile. Investigate drift after deploys, traffic changes or a new bottleneck.
4. On a false-safe decision or incompatible result, suspend recommendations. Return to the previous manual sizing process. Redirect the gateway to the prior digest and verify health, authentication and both example outputs before resuming. If the previous model shares the defect, stay on manual review. Retain affected evidence and rerun held-out tests on a corrected build.
5. Rehearse with two isolated instances on different loopback ports. Record both digests. Switch a test client's URL to the candidate and back to the original. Check that clients can still parse results. No database migration or infrastructure changes are involved.

## Production acceptance remains workload-specific

Choose a real service owner and define latency and error objectives before collecting data. Use an isolated staging fleet with production-equivalent limits. Freeze the forecast, rates and profile before testing at least ten independent cases. Warm up, then hold each step for three five-minute windows. Measure actual offered load, latency histograms, failures, routing skew, cold caches, retries and downstream budgets. Reject invalid runs. Exercise loss of each zone independently including the transition without relying on new pods. Do not interrupt production.

Compare against existing recommendations for at least two representative peaks. Track cost and missed SLOs. Run [the pilot checks](evidence.md) and review the raw evidence. Require the owner to sign off on the specific build, workload range and expiry. A changed profile or unsafe miss requires new evidence. Independent team adoption and production sign-off cannot be inferred from the local demonstrations.
