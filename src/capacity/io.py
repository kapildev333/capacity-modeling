"""Transport rules shared by the command line and API."""

import json
import math
from typing import Any

MAX_BODY = 32 * 1024
MAX_BATCH = 1024 * 1024


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate JSON keys")
    return result


def _number(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("nonfinite number")
    return value


def parse_object(body: bytes, *, max_bytes: int = MAX_BODY) -> dict[str, Any]:
    if len(body) > max_bytes:
        raise ValueError(f"JSON exceeds {max_bytes} bytes")
    try:
        obj = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_constant=_number,
            parse_float=_number,
        )
        # An escaped unpaired surrogate is invalid UTF-8 on output.
        json.dumps(obj, ensure_ascii=False).encode()
    except (ValueError, RecursionError) as exc:
        raise ValueError(
            "expected UTF-8 JSON with unique keys and finite numbers"
        ) from exc
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")  # noqa: TRY004 - invalid payload, not a Python argument
    return obj
