# Capacity client for Go

This directory is a standalone Go 1.22+ module with no external dependencies. It calls a running capacity planner over HTTP. Keep the server URL and credentials in trusted application configuration, separate from scenario data.

## Run once

Set `CAPACITY_URL` to your API origin, for example `http://127.0.0.1:8000` for a local server. Use HTTPS for any other host. Omit the route, username, password, query and fragment. Supply `CAPACITY_API_KEY` from your secret manager. The client accepts 32–4,096 printable ASCII characters without spaces and at least eight distinct characters.

From this directory, run the following commands.

```sh
go test ./...
go run ./cmd/plan <<'JSON'
{
  "schema": "1.0",
  "model": "http.v1",
  "peak_rps": 1200,
  "tested_rps_per_pod": 100,
  "usable_fraction": 0.8,
  "zones": 3,
  "zones_lost": 1,
  "db_budget_qps": 1600,
  "queries_per_request": 1,
  "evidence": "synthetic-lab-01"
}
JSON
```

The example returns 24 pods with `illustrative` status. The command exits 0 for every valid plan, including an `infeasible` result. Standard output contains the complete JSON response, byte for byte. For an input file use `go run ./cmd/plan < scenario.json`. An invalid input, configuration error, request failure or unexpected response produces a nonzero exit and a short message on standard error. HTTP errors report the status code without the response body.

## Embed in another Go module

For a client directory at `./capacity-go`, add these lines to the consuming module's `go.mod`, adjusting the relative path as needed.

```go
require capacity.local/client v0.0.0
replace capacity.local/client => ./capacity-go
```

Inside a function returning `error`, with an existing `ctx context.Context` and a complete scenario in `scenario []byte`, import `capacity.local/client`, `os` and `fmt` and call the client as follows.

```go
c, err := client.New(os.Getenv("CAPACITY_URL"), os.Getenv("CAPACITY_API_KEY"))
if err != nil {
    return err
}
defer c.CloseIdleConnections()
plan, err := c.Plan(ctx, scenario)
if err != nil {
    return err
}
fmt.Println(plan.Status, plan.TotalUnits, plan.Unit)
return nil
```

Reuse the client across requests. A valid `infeasible` plan is a successful call that reports a resource shortfall. Check `plan.Status`, `plan.Warnings` and `plan.Constraints` before interpreting counts. None of the statuses authorizes deployment. Model-specific quantities are available in `plan.Details` and the complete wire result is in `plan.Raw`. Use `errors.As` with a `*client.HTTPError` to identify HTTP 401 for authentication or 422 for scenario validation.

The client sends one POST to `/v1/plans` using direct connections without proxy discovery, automatic redirects or application retries. It bounds request bodies at 32 KiB and response bodies at 128 KiB. The overall HTTP timeout is ten seconds, with shorter connection and header limits. Pass a context with an earlier deadline to shorten it. The client checks the v1 envelope and response shape. The server validates workload inputs and calculates the plan.
