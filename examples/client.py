"""Run at the repository root after installing the Python package."""

import json
from pathlib import Path

from capacity import plan

scenario = json.loads(Path("examples/http.json").read_text())
result = plan(scenario)
print(result.model_dump_json(indent=2, by_alias=True))
