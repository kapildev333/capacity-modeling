"""Local CLI. Only telemetry --endpoint can access a network."""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from datetime import date
from typing import Any

from pydantic import ValidationError

from .core import Plan, Scenario, plan
from .forecast import forecast
from .io import MAX_BODY, parse_object
from .telemetry import query_prometheus, read_snapshot
from .validation import validate


def parser() -> argparse.ArgumentParser:
    app = argparse.ArgumentParser(prog="capacity", description=__doc__)
    cmds = app.add_subparsers(dest="command", required=True)
    size = cmds.add_parser("plan", help="size an HTTP or worker fleet")
    size.add_argument("file", help="scenario JSON path or - for standard input")
    size.add_argument("--as-of", type=date.fromisoformat, help="replay date YYYY-MM-DD")
    size.add_argument(
        "--text", action="store_true", help="print a human-readable report"
    )
    schema = cmds.add_parser("schema", help="emit a JSON Schema")
    schema.add_argument("kind", choices=["scenario", "plan"])
    future = cmds.add_parser("forecast", help="forecast the next weekly peak")
    future.add_argument("file")
    future.add_argument("--launch-factor", type=float, default=1.0)
    gate = cmds.add_parser("validate", help="check held-out evidence and pilot gates")
    gate.add_argument("file")
    prom = cmds.add_parser("telemetry", help="summarize aggregate Prometheus data")
    source = prom.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot")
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
    if args.command == "plan":
        if args.file == "-":
            body = sys.stdin.buffer.read(MAX_BODY + 1)
        else:
            with open(args.file, "rb") as stream:
                body = stream.read(MAX_BODY + 1)
        result = plan(parse_object(body), as_of=args.as_of)
        output = (
            _render(result)
            if args.text
            else result.model_dump(mode="json", by_alias=True)
        )
        return output, 0
    if args.command == "schema":
        if args.kind == "scenario":
            return Scenario.model_json_schema(), 0
        return Plan.model_json_schema(mode="serialization"), 0
    if args.command == "forecast":
        return forecast(args.file, launch_factor=args.launch_factor), 0
    if args.command == "validate":
        report = validate(args.file)
        return report, 0 if report["pass"] else 3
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
