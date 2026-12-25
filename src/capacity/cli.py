"""Offline planning and research, with opt-in telemetry and loopback dashboard."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .batch import batch
from .core import Plan, plan
from .forecast import forecast
from .integration import doctor, init, schema
from .io import MAX_BATCH, MAX_BODY, parse_object
from .telemetry import query_prometheus, read_snapshot
from .validation import validate


def parser() -> argparse.ArgumentParser:
    app = argparse.ArgumentParser(prog="capacity", description=__doc__)
    cmds = app.add_subparsers(dest="command", required=True)
    size = cmds.add_parser("plan", help="size an HTTP or worker fleet")
    size.add_argument("file", help="scenario JSON path or - for standard input")
    size.add_argument(
        "--require-feasible",
        action="store_true",
        help="exit 3 unless status is feasible",
    )
    sim = cmds.add_parser(
        "simulate", help="run a queue, risk or discrete-event experiment"
    )
    sim.add_argument("file", help="simulation JSON path or -")
    matrix = cmds.add_parser(
        "compare", help="compare HTTP workloads and rollout limits"
    )
    matrix.add_argument("file", help="comparison JSON path or -")
    matrix.add_argument(
        "--as-of", type=date.fromisoformat, help="replay date YYYY-MM-DD"
    )
    ui = cmds.add_parser("dashboard", help="open a local planning session (api extra)")
    ui.add_argument("--port", type=int, default=8765)
    size.add_argument("--as-of", type=date.fromisoformat, help="replay date YYYY-MM-DD")
    size.add_argument(
        "--text", action="store_true", help="print a human-readable report"
    )
    notes = cmds.add_parser("research", help="retrieve excerpts from local notes")
    notes.add_argument("question")
    notes.add_argument("sources", nargs="+", type=Path)
    notes.add_argument(
        "--gguf", type=Path, help="optional trusted model for offline llama-completion"
    )
    bootstrap = cmds.add_parser(
        "init", help="create a portable integration starter in a new directory"
    )
    bootstrap.add_argument("directory", type=Path)
    check = cmds.add_parser(
        "doctor", help="check compatibility using built-in synthetic fixtures"
    )
    check.add_argument(
        "--remote",
        action="store_true",
        help="also verify CAPACITY_URL with CAPACITY_API_KEY",
    )
    multi = cmds.add_parser(
        "batch", help="plan independent services and workers together"
    )
    multi.add_argument("file", help="workload manifest or - for standard input")
    multi.add_argument(
        "--as-of", type=date.fromisoformat, help="replay date YYYY-MM-DD"
    )
    multi.add_argument(
        "--require-feasible",
        action="store_true",
        help="exit 3 unless every workload is feasible",
    )
    contract = cmds.add_parser("schema", help="emit JSON Schema or OpenAPI")
    contract.add_argument(
        "kind", choices=["scenario", "plan", "manifest", "batch", "openapi"]
    )
    future = cmds.add_parser("forecast", help="forecast the next weekly peak")
    future.add_argument("file")
    future.add_argument("--launch-factor", type=float, default=1.0)
    gate = cmds.add_parser("validate", help="check held-out evidence and pilot gates")
    gate.add_argument("file")
    gate.add_argument("--policy", help="local validation policy JSON")
    prom = cmds.add_parser("telemetry", help="summarize aggregate Prometheus data")
    source = prom.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot")
    source.add_argument("--otel", help="local OTLP metrics JSON")
    prom.add_argument("--service", help="service.name in the OTLP export")
    source.add_argument("--endpoint", help="trusted Prometheus URL")
    prom.add_argument("--job")
    return app


def _render(result: Plan) -> str:
    lines = [f"{result.model} | {result.status} | {result.total_units} × {result.unit}"]
    lines.extend(f"  {item}" for item in result.trace)
    if result.cost_usd is not None:
        lines.append(f"Cost (USD) {result.cost_usd:,.2f}")
    lines.extend(f"Warning: {item}" for item in result.warnings)
    return "\n".join(lines)


def execute(args: argparse.Namespace) -> tuple[str | dict[str, Any], int]:
    if args.command == "dashboard":
        from .dashboard import serve

        serve(args.port)
        return "Dashboard stopped", 0
    if args.command == "init":
        return init(args.directory), 0
    if args.command == "doctor":
        return doctor(args.remote), 0
    if args.command in ("plan", "simulate", "compare", "batch"):
        limit = MAX_BATCH if args.command == "batch" else MAX_BODY
        if args.file == "-":
            body = sys.stdin.buffer.read(limit + 1)
        else:
            with open(args.file, "rb") as stream:
                body = stream.read(limit + 1)
        if args.command == "batch":
            payload = batch(parse_object(body, max_bytes=limit), as_of=args.as_of)
            return payload, 3 if args.require_feasible and not payload[
                "all_feasible"
            ] else 0
        if args.command == "compare":
            from .compare import compare

            return compare(parse_object(body), as_of=args.as_of), 0
        if args.command == "simulate":
            from .simulation import simulate

            return simulate(parse_object(body)), 0
        result = plan(parse_object(body), as_of=args.as_of)
        output = (
            _render(result)
            if args.text
            else result.model_dump(mode="json", by_alias=True)
        )
        return output, 3 if args.require_feasible and result.status != "feasible" else 0
    if args.command == "research":
        from .research import research

        return research(args.question, args.sources, args.gguf), 0
    if args.command == "schema":
        return schema(args.kind), 0
    if args.command == "forecast":
        return forecast(args.file, launch_factor=args.launch_factor), 0
    if args.command == "validate":
        report = validate(args.file, policy=args.policy)
        return report, 0 if report["pass"] else 3
    if args.otel is not None:
        from .otel import read_otel

        if args.job is not None:
            raise ValueError("--job applies only to --endpoint")
        return read_otel(args.otel, service=args.service), 0
    if args.service is not None:
        raise ValueError("--service applies only to --otel")
    if args.snapshot is not None:
        if args.job is not None:
            raise ValueError("--job applies only to --endpoint")
        return read_snapshot(args.snapshot), 0
    if not args.job:
        raise ValueError("--job is required with --endpoint")
    return query_prometheus(
        args.endpoint, job=args.job, token=os.environ.get("PROMETHEUS_TOKEN")
    ), 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        value, code = execute(parser().parse_args(argv))
        print(
            value
            if isinstance(value, str)
            else json.dumps(value, indent=2, allow_nan=False)
        )
        return code
    except ValidationError as exc:
        for err in exc.errors(include_input=False, include_context=False):
            field = ".".join(str(x) for x in err["loc"])
            print(f"{field}: {err['msg']}", file=sys.stderr)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"capacity: {exc}", file=sys.stderr)
    return 2
