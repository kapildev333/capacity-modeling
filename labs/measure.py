"""Run a short isolated curve. Requires the k6 executable on PATH."""

import argparse
import csv
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import httpx
import uvicorn

from .service import Settings, make_app

SCRIPT = Path(__file__).with_name("workload.js").resolve()


@contextmanager
def serve(config: Settings) -> Iterator[int]:
    # Bind before running the server to exclude port reuse by another service.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(make_app(config), log_level="warning", lifespan="off")
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(500):
                if server.started:
                    break
                time.sleep(0.01)
            if not server.started:
                raise RuntimeError("Local service did not start")
            yield sock.getsockname()[1]
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("Local service did not stop")


def classify(metrics: dict[str, float], expected: int) -> str:
    # k6 may schedule a boundary iteration at the exact end of the window.
    if (
        metrics["dropped"]
        or metrics["sent"] != metrics["completed"]
        or abs(metrics["sent"] - expected) > 1
    ):
        return "invalid"
    return (
        "pass"
        if metrics["p95_ms"] <= 200 and metrics["error_fraction"] < 0.005
        else "fail"
    )


def run(config: Settings, rate: int, seconds: int) -> dict[str, float | str]:
    with serve(config) as port, tempfile.TemporaryDirectory() as home:
        # Don't inherit proxies, cloud output settings, or user k6 configuration.
        result = subprocess.run(
            ["k6", "run", "--quiet", "--address", "", str(SCRIPT)],
            check=False,
            capture_output=True,
            text=True,
            timeout=seconds + 15,
            env={
                "PATH": os.environ["PATH"],
                "HOME": home,
                "K6_NO_USAGE_REPORT": "true",
                "LAB_RATE": str(rate),
                "LAB_SECONDS": str(seconds),
                "LAB_PORT": str(port),
            },
        )
        if result.returncode:
            raise RuntimeError(result.stderr)
        metrics = json.loads(result.stdout)
        with httpx.Client(trust_env=False) as client:
            stats = (
                client.get(f"http://127.0.0.1:{port}/stats").raise_for_status().json()
            )
    return {
        **asdict(config),
        "target_rps": rate,
        "seconds": seconds,
        **{k: round(v, 5) for k, v in {**metrics, **stats}.items()},
        "completed_rps": round(metrics["completed"] / stats["observed_seconds"], 2),
        "goodput_rps": round(
            metrics["completed"]
            * (1 - metrics["error_fraction"])
            / stats["observed_seconds"],
            2,
        ),
        "verdict": classify(metrics, rate * seconds),
    }


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--seconds", type=int, default=4)
    cli.add_argument("--repeats", type=int, default=2)
    cli.add_argument("--app-ms", type=int, default=20)
    cli.add_argument("--db-ms", type=int, default=20)
    cli.add_argument("--db-slots", type=int, default=1)
    args = cli.parse_args()
    if not (
        1 <= args.seconds <= 300
        and 1 <= args.repeats <= 3
        and 1 <= args.app_ms <= 200
        and 1 <= args.db_ms <= 200
        and 1 <= args.db_slots <= 10
    ):
        cli.error("Use 1–300 seconds, 1–3 repeats, 1–200 ms delays and 1–10 DB slots")
    writer = None
    invalid = False
    for trial in range(1, args.repeats + 1):
        for n in (1, 2, 3):
            config = Settings(n, args.db_slots, args.app_ms, args.db_ms)
            for rate in (15, 35, 60):
                row = {"trial": trial, **run(config, rate, args.seconds)}
                if writer is None:
                    writer = csv.DictWriter(
                        sys.stdout, fieldnames=list(row), lineterminator="\n"
                    )
                    writer.writeheader()
                writer.writerow(row)
                sys.stdout.flush()
                invalid |= row["verdict"] == "invalid"
    return int(invalid)


if __name__ == "__main__":
    sys.exit(main())
