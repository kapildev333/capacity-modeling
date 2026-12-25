# How a fast response can still mean overload

At 60 requests/s the local quote service returned errors on 44.4% of attempts, although every window met the 200 ms p95 limit. Raising the catalog's concurrency from one slot to two restored both objectives in the follow-up. [Inspect the recorded requests](../labs/sample/raw.csv) or [compare the intervention](../labs/sample/control/summary.csv).

## Run the experiment

From a source checkout with Python 3.12 and uv, use fresh output directories. The generator and both services run locally without k6 or cloud credentials.

```sh
uv sync --locked --extra api
uv run --no-sync python -m labs.benchmark --target demo --rates 10,30,60 \
  --seconds 2 --repeats 3 --seed 42 --output runs/demo
uv run --no-sync python -m labs.benchmark --target demo --rates 60 \
  --seconds 2 --repeats 3 --seed 42 --slots 2 --output runs/control
uv run --no-sync pytest -q tests/test_benchmarks.py
```

Each window starts two fresh HTTP servers on separate loopback ports and event loops in a single Python process. A GET to the frontend's `/quote` spends 8 ms on simulated work and requests `/price` from the catalog. The catalog has one slot by default. Each successful lookup occupies a slot for 30 ms. Requests that wait more than 120 ms for admission get HTTP 503. The frontend propagates that failure. The optimistic sustained ceiling is about 33.3 successful lookups/s per catalog slot.

Before running, predict which rates should overload the catalog. Then compare each window against **both** criteria. Require client p95 ≤ 200 ms and errors strictly below 0.5%. These are illustrative thresholds.

| Catalog slots | Target/s | Passing windows | Mean window p95 | Mean errors | Mean successes/s |
|---:|---:|---:|---:|---:|---:|
| 1 | 10 | 3 of 3 | 50.5 ms | 0% | 10.00 |
| 1 | 30 | 3 of 3 | 65.0 ms | 0% | 29.62 |
| 1 | 60 | 0 of 3 | 170.7 ms | 44.4% | 31.14 |
| 2 | 60 | 3 of 3 | 54.8 ms | 0% | 59.00 |

The nine baseline windows scheduled 600 requests and the follow-up scheduled 360, with no missed launches. Every nominal window lasted two seconds, including cold connections. The three baseline 30/s p95 observations were 55.6, 60.8 and 78.7 ms. The sample variance was 147.0 ms². A single summary hides that variation. The second configuration was tested later, so time order and competing load could also influence the result.

## Controls and scope

- Each repetition shuffles the rates once using the supplied unsigned 32-bit seed. The seed reproduces the order. Latency varies with scheduling, connection setup and other activity.
- Use 1–10 distinct integer rates from 1–100/s, 1–300 seconds (`--seconds` or `--duration`), 1–10 repeats and at most 100,000 scheduled attempts per experiment. `--slots` selects 1–10 catalog slots in demo mode.
- The open generator schedules attempts independently of response time. It drops a launch when all 48 client slots are occupied or it is at least one interval late. A missed launch invalidates the window. An invalid window or harness failure produces a nonzero exit. An observed service failure is a valid measurement.
- The client sends one GET per launch with no retries, redirects or environment proxies. A two-second deadline covers the call. Responses above 1 MiB count as errors. Aggregate p95 includes failed attempts. A small p95 alone is insufficient when the service rejects expensive work.
- The demo shares local resources with the generator. Zero dropped launches cannot establish generator headroom. The transport, service delays and single request class are a learning exercise. Apply the [evidence requirements](evidence.md) before drawing production conclusions.

## Optional authorized loopback test

Use only a disposable service you own or have explicit approval to load. The only accepted custom address is `http://127.0.0.1:PORT/path`, with a port from 1024 through 65535 and a simple path. Credentials, query strings, redirects to other targets and named hosts are unsupported. The flag acknowledges authorization. The runner cannot verify the service behind a port forward.

For example, if you already have a **local, isolated** Online Boutique deployment with a frontend service on port 80, verify the context and service mapping first. Substitute the actual local context and namespace. Keep the forward open in one terminal.

```sh
kubectl --context LOCAL_DEMO --namespace DEMO port-forward --address 127.0.0.1 service/frontend 18080:80
```

In a second terminal, start with a low rate on the approved read-only path.

```sh
uv run --no-sync python -m labs.benchmark --target http://127.0.0.1:18080/ \
  --authorize-local --rates 1,2 --seconds 5 --repeats 2 --output runs/local-demo
```

Stop the forward with Ctrl-C. This measures the specific endpoint through the tunnel. The built-in servers are skipped and the external fixture is left running across windows. Record its authorized configuration separately. The checked-in study used only the built-in demo.

## Data dictionary

The [baseline](../labs/sample/) and [two-slot intervention](../labs/sample/control/) use the same four files. Output directories are never overwritten. The tests verify file digests and recompute the published tables from the recorded observations.

| File | Fields and interpretation |
|---|---|
| [metadata.json](../labs/sample/metadata.json) | Schema, UTC start, target type, rates in input order, seconds, repeats, seed, demo parameters, limits, dependency versions and SHA-256 digests of the CSVs. Custom URLs and payloads are omitted. |
| [raw.csv](../labs/sample/raw.csv) | One row per scheduled attempt. `order` identifies the window, `trial` the repetition and `rate` the offered requests/s. `index` starts at zero per window. `scheduled_ms` is relative to the window start. `lag_ms` is dispatch delay. `latency_ms` runs from dispatch through reading the body and is blank for a missed launch. `outcome` is the HTTP status, `dropped`, `transport_error` or `too_large`. Only 2xx outcomes count as successes. |
| [windows.csv](../labs/sample/windows.csv) | The same window keys plus scheduled, completed and dropped counts. Completed includes failed calls. `error_fraction` uses completed calls as denominator. `p95_ms` is the nearest-rank 95th percentile. `elapsed_s` spans at least the requested window and includes drain time. `goodput_rps` is successful completions divided by elapsed seconds. `verdict` is pass, fail or invalid. |
| [summary.csv](../labs/sample/summary.csv) | One row per rate, with total, valid and passing window counts. `_mean` is the unweighted mean of valid window values. `_variance` is sample variance across valid windows, in squared units, blank below two valid windows. The mean of window percentiles differs from the pooled percentile. |

Keep the exact checkout and lockfile with your study. Reject a partial directory that lacks its final metadata. Preserve failed windows when comparing trials. For a stronger follow-up, interleave the capacity variants and add an unseen offered rate before interpreting the effect.
