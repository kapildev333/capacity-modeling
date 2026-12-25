# Java 17+ HTTP bridge

`Plan.java` uses only the JDK to call `POST /v1/plans`. **The bridge does not parse or validate the returned plan.** Run it from a trusted backend. Have the launcher inject `CAPACITY_API_KEY` from the same secret as the server. Use 32–4,096 printable ASCII characters without spaces and at least eight distinct characters. Keep request logging disabled when using credentials.

From the directory containing the `java` folder, set `CAPACITY_URL` to the planner origin and run the example. Only literal IPv4 loopback supports HTTP. Use HTTPS elsewhere, without any path, credentials, query or fragment.

```sh
export CAPACITY_URL=http://127.0.0.1:8000
java java/Plan.java <<'JSON'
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

The command exits 0 on a successful HTTP response, including an `infeasible` result. Validate the returned JSON in your application before relying on it. Expect eight workers and an `infeasible` decision, since only seven slots are available. To use your own scenario, run `java java/Plan.java < scenario.json`. A successful HTTP response goes to standard output unchanged. A failed request exits nonzero with a short diagnostic on standard error. HTTP 401 indicates an authentication failure and 422 indicates a scenario validation error.

## Embed in a backend

Copy `Plan.java` into your sources and add your package declaration. Supply a UTF-8 JSON byte array and call the blocking method from a thread where network I/O is appropriate.

```java
byte[] response = Plan.submit(
    System.getenv("CAPACITY_URL"), System.getenv("CAPACITY_API_KEY"), scenarioBytes);
```

Handle `IOException` and propagate or restore interruption when handling `InterruptedException`. The method reuses an HTTP client, connects directly without a proxy, follows no redirects and limits connection time to three seconds and the full HTTP exchange to ten seconds. Inputs are capped at 32 KiB and response bodies at 128 KiB.

This is a raw transport bridge. It checks the media type and passes through the response bytes without parsing JSON. Use your application's JSON library to validate the [v1 contract](../openapi.json), including schema, model, status, units and required fields. Review constraints and warnings before acting on a count.
