# Private development build 0.9.0.dev0

This checkout integrates the proposed milestones in one development build. The numbers below group features. There have been no intermediate public releases.

| Milestone | Delivered | Verification |
| --- | --- | --- |
| 0.2 | Trusted Python model registration, configurable experiments and validation | Independent storage wheel, policy tests |
| 0.3 | Erlang C, paired Monte Carlo draws and discrete events | M/M/2 analytic check and recorded synthetic trials |
| 0.4 | Local dashboard, pricing, pinned comparisons and JSON download | Browser exercise and session isolation |
| 0.5 | Two local services and a sequential catalog follow-up | 960 scheduled requests and twelve recorded windows |
| 0.6 | Local evidence retrieval, optional llama.cpp passage selection | Source membership tests and local model smoke check |
| 0.7 | Offline replay, SQLite, input digests and HTML | CSV recomputation and report tests |
| 0.8 | OTLP JSON import, Prometheus cross-check and rollout comparisons | Matched synthetic telemetry and static budget tests |
| 0.9 | Citation file, contribution guide, security notes, dependency inventory | Isolated wheel, locked dependencies and local release checks |

## Design decisions

1. **Preserve the v1 contract.** Plugins are registered explicitly in a separate Python registry. A plugin has its own envelope. Installed packages cannot silently change the built-in HTTP schema.
2. **Keep the dashboard local.** A separate factory creates a short-lived loopback instance with its own token. It calls the same planner and uses bundled HTML, CSS and JavaScript. No external scripts or cloud storage are required.
3. **Separate evidence from approvals.** Simulations and research policies cannot unlock a deployment. AI can select text and suggest tests. Evidence values come from the original passages or deterministic code.
4. **Use the standard library for storage and simulation.** SQLite is sufficient for this single-computer study. The benchmark runs two local HTTP servers using synthetic service delays. It avoids needing a Kubernetes cluster for the default exercise.

## Before considering a public release

- Rebuild from a fresh checkout with `scripts/check`. Generate the [dependency inventory](dependencies.md), audit pinned versions and review notices for the chosen distribution. Include third-party tools, models and data separately if redistributing them.
- Run `scripts/smoke-container`, `python scripts/smoke_prometheus.py` and the [study replay](platform.md#reproduce-the-research). Review screen layouts, worker and HTTP arithmetic, error paths, token isolation and exported files.
- Inspect every branch, historical author field, PR, notebook, PDF and image for personal details and private data. Resolve any earlier commit identity exposure with the owner before changing visibility.
- Obtain the owner's separate decisions on code, documentation and dataset licensing, citation identity, distribution channels and visibility. No licence or publication is implied by this build.
- Calibrate and test on an authorized deployment before describing it as production validated. Include sustained loads, retries, failure transitions, scheduler headroom and independent peak holdouts. Obtain the service owner's sign-off.
