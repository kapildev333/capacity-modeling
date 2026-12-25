"""Bounded, open-arrival replay for the local demo or an authorized loopback GET."""

import argparse
import asyncio
import csv
import hashlib
import json
import math
import os
import random
import re
import statistics
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, TextIO

import httpx

from .demo import CATALOG_MS, FRONTEND_MS, QUEUE_MS, demo
from .measure import parse_rates

MAX_ACTIVE = 48
MAX_BYTES = 1_048_576
DEADLINE = 2
TARGET = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})/[A-Za-z0-9/_-]{0,120}")


@dataclass(frozen=True)
class Experiment:
    rates: tuple[int, ...] = (10, 30, 60)
    seconds: int = 2
    repeats: int = 3
    seed: int = 42
    slots: int = 1
    target: str = "demo"
    authorize_local: bool = False

    def __post_init__(self) -> None:
        if (
            not 1 <= len(self.rates) <= 10
            or len(set(self.rates)) != len(self.rates)
            or not all(1 <= r <= 100 for r in self.rates)
        ):
            raise ValueError("Use 1 to 10 distinct rates between 1 and 100")
        if not (
            1 <= self.seconds <= 300
            and 1 <= self.repeats <= 10
            and 1 <= self.slots <= 10
            and 0 <= self.seed < 2**32
        ):
            raise ValueError(
                "Use 1–300 seconds, 1–10 repeats/slots and an unsigned 32-bit seed"
            )
        if sum(self.rates) * self.seconds * self.repeats > 100_000:
            raise ValueError("At most 100000 scheduled requests per experiment")
        if self.target != "demo":
            match = TARGET.fullmatch(self.target)
            if (
                not self.authorize_local
                or not match
                or not 1024 <= int(match[1]) <= 65535
            ):
                raise ValueError(
                    "Custom targets require --authorize-local and http://127.0.0.1:PORT/path"
                )
            if self.slots != 1:
                raise ValueError("Catalog capacity only applies to the built-in demo")

    def schedule(self) -> Iterator[tuple[int, int]]:
        rng = random.Random(self.seed)
        for trial in range(1, self.repeats + 1):
            block = list(self.rates)
            rng.shuffle(block)
            for rate in block:
                yield trial, rate


@contextmanager
def endpoint(config: Experiment) -> Iterator[str]:
    if config.target == "demo":
        with demo(config.slots) as url:
            yield url
    else:
        yield config.target


@dataclass(frozen=True)
class Sample:
    index: int
    scheduled_ms: float
    lag_ms: float
    latency_ms: float | None
    outcome: str


async def _request(client: httpx.AsyncClient, url: str) -> str:
    try:
        async with asyncio.timeout(DEADLINE):
            # Never send stored cookies or credentials. Ignore redirects and proxies.
            req = httpx.Request("GET", url, headers={"Accept-Encoding": "identity"})
            response = await client.send(req, stream=True, follow_redirects=False)
            try:
                size = 0
                async for chunk in response.aiter_raw():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        return "too_large"
                return str(response.status_code)
            finally:
                await response.aclose()
    except (httpx.HTTPError, TimeoutError):
        return "transport_error"


async def _window(url: str, rate: int, seconds: int) -> list[Sample]:
    """A missed scheduling slot is recorded, never backfilled with a burst."""
    clock = asyncio.get_running_loop().time
    rows: list[Sample] = []
    active = 0
    async with httpx.AsyncClient(trust_env=False) as client:
        start = clock()

        async def fire(index: int) -> None:
            nonlocal active
            sent = clock()
            scheduled = index / rate
            lag = sent - (start + scheduled)
            try:
                if lag >= 1 / rate:
                    rows.append(
                        Sample(index, scheduled * 1000, lag * 1000, None, "dropped")
                    )
                    return
                status = await _request(client, url)
                rows.append(
                    Sample(
                        index,
                        scheduled * 1000,
                        lag * 1000,
                        (clock() - sent) * 1000,
                        status,
                    )
                )
            finally:
                active -= 1

        async with asyncio.TaskGroup() as group:
            for i in range(rate * seconds):
                due = start + i / rate
                await asyncio.sleep(max(0, due - clock()))
                if active >= MAX_ACTIVE:
                    rows.append(
                        Sample(
                            i, i / rate * 1000, (clock() - due) * 1000, None, "dropped"
                        )
                    )
                    continue
                active += 1
                group.create_task(fire(i))
            await asyncio.sleep(max(0, start + seconds - clock()))
    return sorted(rows, key=lambda row: row.index)


def summarize(rows: list[Sample], rate: int, seconds: int) -> dict[str, Any]:
    latencies = sorted(r.latency_ms for r in rows if r.latency_ms is not None)
    elapsed = max(
        seconds,
        max((r.scheduled_ms + r.lag_ms + (r.latency_ms or 0)) / 1000 for r in rows),
    )
    completed = len(latencies)
    dropped = len(rows) - completed
    successes = sum(r.outcome.isdigit() and 200 <= int(r.outcome) < 300 for r in rows)
    p95 = latencies[math.ceil(0.95 * completed) - 1] if completed else None
    errors = 1 - successes / completed if completed else None
    if dropped or completed != rate * seconds or p95 is None or errors is None:
        verdict = "invalid"
    elif p95 <= 200 and errors < 0.005:
        verdict = "pass"
    else:
        verdict = "fail"
    return {
        "scheduled": len(rows),
        "completed": completed,
        "dropped": dropped,
        "error_fraction": errors,
        "p95_ms": p95,
        "elapsed_s": elapsed,
        "goodput_rps": successes / elapsed,
        "verdict": verdict,
    }


def aggregate(windows: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for rate in sorted({w["rate"] for w in windows}):
        group = [w for w in windows if w["rate"] == rate]
        valid = [w for w in group if w["verdict"] != "invalid"]
        stats: dict[str, Any] = {
            "rate": rate,
            "windows": len(group),
            "valid": len(valid),
            "passed": sum(w["verdict"] == "pass" for w in valid),
        }
        for key in ("p95_ms", "goodput_rps", "error_fraction"):
            values = [w[key] for w in valid]
            stats[key + "_mean"] = statistics.mean(values) if values else None
            stats[key + "_variance"] = (
                statistics.variance(values) if len(values) > 1 else None
            )
        yield stats


def write_batch(stream: TextIO, rows: list[dict[str, Any]]) -> None:
    """Persist a complete batch before starting the next window."""
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    if stream.tell() == 0:
        writer.writeheader()
    writer.writerows(rows)
    stream.flush()
    os.fsync(stream.fileno())


def run(config: Experiment, output: Path) -> int:
    output.mkdir(parents=True, exist_ok=False)
    started = datetime.now(UTC).isoformat()
    source_hashes = {
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ("benchmark.py", "demo.py", "measure.py", "service.py")
    }
    windows: list[dict[str, Any]] = []
    with (
        (output / "raw.csv").open("x", encoding="utf-8", newline="") as raw,
        (output / "windows.csv").open("x", encoding="utf-8", newline="") as index,
    ):
        for order, (trial, rate) in enumerate(config.schedule(), 1):
            with endpoint(config) as url:
                samples = asyncio.run(_window(url, rate, config.seconds))
            key = {"order": order, "trial": trial, "rate": rate}
            window = {**key, **summarize(samples, rate, config.seconds)}
            # The window index is written last so an interrupted raw batch
            # cannot appear to be a fully recorded window.
            write_batch(raw, [{**key, **asdict(s)} for s in samples])
            write_batch(index, [window])
            windows.append(window)
    with (output / "summary.csv").open("x", encoding="utf-8", newline="") as summary:
        write_batch(summary, list(aggregate(windows)))
    is_demo = config.target == "demo"
    metadata = {
        "schema": "benchmark.v1",
        "started_utc": started,
        "target": "demo" if is_demo else "authorized_loopback",
        "rates": config.rates,
        "seconds": config.seconds,
        "repeats": config.repeats,
        "seed": config.seed,
        "demo": {
            "slots": config.slots,
            "catalog_ms": CATALOG_MS,
            "frontend_ms": FRONTEND_MS,
            "catalog_queue_ms": QUEUE_MS,
        }
        if is_demo
        else None,
        "policy": {
            "concurrency": MAX_ACTIVE,
            "max_bytes": MAX_BYTES,
            "deadline_s": DEADLINE,
            "max_p95_ms": 200,
            "error_fraction_exclusive": 0.005,
        },
        "versions": {
            "python": ".".join(map(str, sys.version_info[:3])),
            **{name: version(name) for name in ("fastapi", "uvicorn", "httpx")},
        },
        "source_sha256": source_hashes,
        "sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(output.glob("*.csv"))
        },
    }
    # Publish the completion marker only once the entire manifest is on disk.
    pending = output / ".metadata.tmp"
    with pending.open("x", encoding="utf-8") as stream:
        json.dump(metadata, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    pending.replace(output / "metadata.json")
    return int(any(w["verdict"] == "invalid" for w in windows))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default="demo")
    parser.add_argument("--authorize-local", action="store_true")
    parser.add_argument("--rates", type=parse_rates, default="10,30,60")
    parser.add_argument("--seconds", "--duration", type=int, default=2)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--slots", type=int, default=1, help="Demo catalog concurrency")
    parser.add_argument("--output", type=Path, required=True)
    params = vars(parser.parse_args())
    output = params.pop("output")
    try:
        return run(Experiment(**params), output)
    except FileExistsError:
        parser.error("Choose a new output directory")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
