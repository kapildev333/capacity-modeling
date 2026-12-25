# Contributing privately

Use the private checkout and the [repository workflow](AGENTS.md). Start with `uv sync --locked --extra api` on Python 3.12. Run `scripts/check` before requesting review. Use the local container and telemetry checks in the [runbook](docs/operations.md) when touching those integrations. Keep hosted workflows off.

## What to include in a change

- For a model, state the input and output units, stability boundary, failure assumptions, rounding and a hand-calculated example. Test zero load, invalid data, saturation and the failure case most likely to give false reassurance. Prefer a [separate plugin](docs/extensions.md) for experimental models.
- For an experiment, record a hypothesis, falsifier, seed, environment, limits, measured error and latency, dropped work, and all failed repetitions. Keep synthetic fixtures small. Write private runs under `runs/` and inspect every artifact before intentionally adding it. Include a command that regenerates the tables.
- For an API change, check the versioned JSON contracts and Python, CLI, HTTP and TypeScript clients. Keep a migration path for incompatible changes. Include local commands and results in the pull request.

No public submissions, telemetry exports, third-party papers, model weights or production logs belong in a private test fixture. See [security guidance](SECURITY.md) and the [release checklist](docs/release.md).
