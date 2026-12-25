# .NET 8 backend example

This command reads one UTF-8 v1 scenario from stdin and writes the full JSON plan to stdout. It uses the .NET 8 SDK and standard library. No extra packages are required.

Run these commands from this folder after starting the planner. Inject `CAPACITY_API_KEY` into this process from the same secret as the service. Keep it out of client applications, source code, shell history and logs.

```sh
dotnet build Plan.csproj -c Release --source .
export CAPACITY_URL=http://127.0.0.1:8000
dotnet bin/Release/net8.0/Plan.dll <<'JSON'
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

Expect eight required workers and `status` equal to `infeasible`. Only seven slots are available. An infeasible plan is a valid response with exit code zero. Check the status, constraints and warnings before making a decision. On input, transport or protocol failures, the command exits with code one and writes a short error to stderr.

`CAPACITY_URL` defaults to the loopback origin shown above. Configure a trusted HTTPS origin elsewhere. The client appends `/v1/plans`, disables redirects, cookies and proxies, and sets a five-second network deadline including response reading. The input limit is 32 KiB and the response limit is 256 KiB. The client checks the response model, version, status, unit count, model-specific details, cost, evidence, evaluation date, trace and warnings. It requires at least one constraint. Each constraint must have a name, a nonnegative requirement and an availability value consistent with its state. Availability is null for an unknown limit and a nonnegative number for a pass or fail. The service validates scenario inputs and performs the capacity calculation.
