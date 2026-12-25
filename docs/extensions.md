# Adding a workload without changing the built-in contracts

A project can supply a model through its own Python package. The extension lives in one registry instance. Existing Python, CLI and HTTP users continue to receive exactly the built-in `http.v1` and `worker.v1` contracts.

## Try the storage example

One copy of 550 GiB needs three volumes of 256 usable GiB. Two independent copies need **six volumes**. The [example package](../examples/extensions/storage/src/capacity_storage/__init__.py) rounds each copy separately and returns its calculation. This teaching example leaves placement, I/O and failure testing to the operator.

Run from the checkout in a disposable virtual environment.

```sh
work="$(mktemp -d)"
uv venv --python 3.12 "$work/venv"
uv pip install --python "$work/venv/bin/python" . ./examples/extensions/storage
"$work/venv/bin/python" - <<'PY'
import json
from pathlib import Path
from capacity.plugins import Registry

registry = Registry()
registry.load("capacity-storage-example", "storage.v1")
print(registry.models())
scenario = json.loads(Path("examples/extensions/storage.json").read_text())
answer = registry.plan(scenario)
assert answer.total_units == 6
print(answer.model_dump_json(indent=2))
PY
```

## Write and register a model

1. Subclass `PluginRequest`. Use a versioned `model` literal such as `storage.v1`, names with units and bounded Pydantic fields. The base class requires `schema` equal to `1.0`, strict input types and known fields.
2. Subclass `ExtensionPlan` with the same model literal and any domain-specific outputs. Include `unit`, integer `total_units` between 0 and 9,007,199,254,740,991 inclusive, `status`, a nonempty `trace` and `warnings`. Keep the [status meanings](models.md#decisions-in-order-of-priority) consistent, including missing evidence and failed constraints.
3. Subclass `Plugin[RequestType, ResultType]`, implement `solve`, then instantiate the class with the model name and its input and output classes. Keep the calculation pure. Pass data snapshots through the request and avoid I/O inside the solver.
4. For code in the host application, call `registry.register(plugin)` directly. For an independent distribution, export that instance in the `capacity.models` group as in the [package metadata](../examples/extensions/storage/pyproject.toml). Use `registry.load(distribution_name, model_name)` once at startup. Reject unknown or duplicate versions rather than replacing a loaded implementation.
5. Test exact boundaries, invalid units, missing data, result round trips and a hand-checked case. Publish input and output schemas with `RequestType.model_json_schema()` and `ResultType.model_json_schema(mode="serialization")`. Keep incompatible changes under a new tag.

The registry serializes each result and validates it against the declared result type. A changed value after the JSON round trip raises an error, including changes caused by a custom serializer. Keep output values stable across serialization.

### Trust boundary

An entry point runs Python with the permissions of the host process. Review and pin the package, its build backend and dependencies before installing. Use trusted configuration for **both** the distribution name and the model name. Do not call `load` using a customer request. Installation, import and execution have no sandbox. The name check cannot establish provenance.

The registry rejects collisions with built-ins, ambiguous matches, unknown models and outputs with an unexpected model or result class. Built-in requests dispatch to the existing planner. Extensions define their own evidence policy and reject the built-in `as_of` argument. Prepare the registry before serving requests. The HTTP service never discovers or loads extensions.

When a plugin returns `feasible`, the registry adds a warning that the built-in evidence and constraint checks did not run. The plugin's own warnings remain visible. Review its evidence and placement rules before relying on its decision.
