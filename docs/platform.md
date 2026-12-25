# A local capacity study

Use Python 3.12 from the checkout. Run `uv sync --locked --extra api` and activate `.venv` first. Install dependencies once. The following exercises run on one computer without a cloud account, API key, external dashboard, or GPU. The hosted GitHub workflows stay off.

## Learn with a checkout service

Run `capacity dashboard`, then open the printed address in a browser on the same computer. Use `--port 8766` if the default port is busy. Stop with Ctrl-C.

1. Set zones lost to 0. At 1,200 requests/s, each of 15 pods has a planned share of 80 requests/s. Pin this baseline.
2. Set zones lost to 1. Read the extra cost of keeping nine more copies ready. The price is a fictional input, with 730 hours held fixed.
3. Set the database budget to 1,000 queries/s. Observe which constraint fails while the pod count stays the same. Expand **Show the math**.
4. Switch to the worker pool. Reduce the deadline from 300 to 150 seconds. The required pool grows from eight to ten. A shorter deadline could exhaust the worker slots.
5. **Export plan** saves both the assumptions and the result. To replay a download, extract its `scenario` object into a new JSON file and pass that file to `capacity plan`. The display includes example zone and worker limits and prices absent from the minimal CLI examples.

This temporary interface always marks its inputs synthetic. A pin lives in page memory. Switching models or resetting clears it. Its token and origin checks protect against cross-site requests. Anyone with access to the local listener can start a planning session. Use a trusted machine and never forward this port. No planning request can install a plugin, load a model file, query telemetry or generate traffic.

## Engineer a change

| Decision | Start here | Inspect |
| --- | --- | --- |
| How much does failover cost? | [Compare six scenarios](compare.md) | Delta from peak, connection budget and rollout slots |
| Can I add a storage workload? | [Install an independent extension](extensions.md) | The six-volume example and explicit trust boundary |
| Does my telemetry agree? | [Compare Prometheus and OTLP](evidence.md#import-opentelemetry-metrics-locally) | Matching windows, throughput, errors and latency |
| Can a new policy relax the pilot? | [Evidence guide](evidence.md) | Relaxed settings require research mode and can never approve a pilot |
| Can I integrate the API? | [Operations guide](operations.md) | Bearer authentication, a pinned contract and a TypeScript client |

Static rollout headroom estimates temporary resource demand. Dynamic scheduling, autoscaler delay, regional failover and speed of recovery require separate timed measurements.

## Reproduce the research

```sh
capacity compare examples/extensions/compare.json
capacity simulate examples/extensions/queue.json
capacity simulate examples/extensions/events.json
capacity simulate examples/extensions/risk.json
python -m labs.reproduce runs/study-01
```

Open `runs/study-01/report.html` locally. The last command recalculates the six checkout cases, Erlang C, discrete events and empirical risk. It checks the CSV digests of the recorded two-service experiment before reading the window and summary tables. It creates a new directory for every run and refuses to overwrite it.

- `results.json` contains the input digests, Python version and calculations. Retain the exact source revision and lockfile with the results. The two examples measure different services.
- `study.sqlite` contains the same calculations as JSON in `results` and twelve timing windows in `windows`. The request observations remain in the [original files](../labs/sample/).
- Run `python -m pytest tests/test_benchmarks.py tests/test_simulation.py` to recompute the tables from the individual attempts and compare the event model with 18 historical trials.
- Follow the [benchmark guide](benchmarks.md) for fresh timed measurements and the [simulation guide](simulation.md) to inspect assumptions. A new measurement should vary. Preserve slow runs, failures and incomplete windows.

Try this query using SQLite or Python's built-in `sqlite3` module.

```sql
SELECT slots, rate, count(*) AS trials,
       round(avg(error_fraction) * 100, 2) AS mean_error_percent,
       round(avg(p95_ms), 1) AS mean_window_p95_ms
FROM windows
GROUP BY slots, rate
ORDER BY rate, slots
```

For the 60/s rows compare 44.44% errors at one catalog slot with 0% at two. The follow-up was sequential and short. Repeat with randomized ordering, longer windows and a previously untested rate before drawing a causal conclusion.

## Explore local evidence with optional AI

```sh
capacity research "When can we apply Little's law?" docs/research.md docs/study.md
capacity research "Which catalog slot changed?" docs/benchmarks.md
```

This ranks passages by shared terms weighted by inverse frequency. It returns up to three excerpts with source numbers, names, line ranges and SHA-256 digests. Supply up to 12 local UTF-8 Markdown, text, CSV or JSON files, each at most 256 KiB. The retriever only reads selected files. It does not parse PDFs. Use your own notes with bibliographic links and page numbers.

To try assisted reading, install [llama.cpp](https://github.com/ggml-org/llama.cpp). Set `CAPACITY_LLAMA` to the absolute path of a trusted `llama-completion` executable or put it in a trusted absolute directory on PATH. Keep untrusted directories off PATH. Responses are limited to 32 KiB. Supply a trusted, compatible local GGUF. No weights ship in the repository.

```sh
capacity research "What is Little's law?" docs/research.md --gguf /path/to/model.gguf
```

The offline subprocess gets the question and excerpts in a temporary file, has no tools and has a two-minute limit. It selects an evidence ID or abstains and can propose a next test. Python obtains the passage from the original input. **Verify relevance yourself.** Matching a source ID cannot establish whether the source supports a claim. Never execute model suggestions automatically.

During development a small model named the right source but misstated Little's Law in a free-form answer. That failure motivated the excerpt-only design. The revised integration was smoke-tested with [Qwen3 0.6B Q8_0](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/tree/23749fefcc72300e3a2ad315e1317431b06b590a) and llama.cpp build 12774. It selected the original P01 passage. That single check does not measure model accuracy. Use the [separate evidence exercise](ai-research.md) to practice auditing claims.

## Installation boundaries

The wheel includes the Python SDK, CLI, simulator, local text retrieval and dashboard assets. The dashboard needs the API extra. The research labs, datasets, scripts and sample extension live in the checkout. The new benchmark uses Python and the API extra. The original load lab still uses a separate k6 installation. No paid account or hosted inference is required.
