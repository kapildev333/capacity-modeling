"""The registry is opt-in and cannot replace the built-in solvers."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from capacity import Scenario, plan
from capacity.plugins import ExtensionPlan, Plugin, PluginRequest, Registry

ROOT = Path("examples/extensions")
STORAGE = json.loads((ROOT / "storage.json").read_text())


def test_empty_registry_preserves_builtins() -> None:
    registry = Registry()
    assert registry.models() == ("http.v1", "worker.v1")
    for name in ("http", "worker"):
        raw = json.loads(Path(f"examples/{name}.json").read_text())
        assert (
            registry.plan(raw)
            == registry.plan(Scenario.model_validate(raw))
            == plan(raw)
        )
    for model in ("storage.v1", ["wrong"], "other.module:call"):
        with pytest.raises(ValueError, match="unknown model"):
            registry.plan({**STORAGE, "model": model})


@pytest.fixture
def example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Registry:
    # Exercise real Python metadata lookup without installing into the project.
    dist = tmp_path / "capacity_storage_example-0.1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Name: capacity-storage-example\nVersion: 0.1.0\n")
    (dist / "entry_points.txt").write_text(
        "[capacity.models]\nstorage.v1 = capacity_storage:plugin\n"
        "wrong.v1 = capacity_storage:plugin\n"
    )
    monkeypatch.syspath_prepend(str(ROOT / "storage/src"))
    monkeypatch.syspath_prepend(str(tmp_path))
    registry = Registry()
    registry.load("capacity-storage-example", "storage.v1")
    return registry


def test_explicit_load_and_isolation(example: Registry) -> None:
    assert example.models()[-1] == "storage.v1"
    result = example.plan(STORAGE)
    assert result.total_units == 6
    assert result.model_dump()["volumes_per_copy"] == 3
    assert result.status == "illustrative"
    assert "storage.v1" not in Registry().models()
    with pytest.raises(ValidationError):
        example.plan({**STORAGE, "copies": "3"})
    with pytest.raises(ValidationError):
        example.plan({**STORAGE, "payload": "extra"})
    with pytest.raises(ValueError, match="as_of"):
        example.plan(STORAGE, as_of=date(2026, 1, 1))


@pytest.mark.parametrize(
    ("package", "model", "message"),
    [
        ("capacity-storage-example", "http.v1", "already registered"),
        ("capacity-storage-example", "storage.v1", "already registered"),
        ("capacity-storage-example", "bad", "versioned"),
        ("capacity-storage-example", "other.v1", "matching entry point"),
        ("capacity-storage-example", "wrong.v1", "selected Plugin"),
        ("a/b", "other.v1", "installed distribution"),
        ("no-such-capacity-plugin-at-all", "other.v1", "not installed"),
    ],
)
def test_loading_errors(
    example: Registry, package: str, model: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        example.load(package, model)


def test_registration_and_result_contracts() -> None:
    class InvalidSolver(Plugin[PluginRequest, ExtensionPlan]):
        def solve(self, scenario: PluginRequest) -> ExtensionPlan:
            return ExtensionPlan(
                model="different.v1",
                unit="test",
                total_units=1,
                status="illustrative",
                trace=["one"],
                warnings=[],
            )

    registry = Registry()
    invalid: Any = None
    with pytest.raises(TypeError):
        registry.register(invalid)
    with pytest.raises(TypeError):
        registry.register(Plugin("bad.v1", invalid, ExtensionPlan))
    registry.register(InvalidSolver("test.v1", PluginRequest, ExtensionPlan))
    with pytest.raises(ValueError, match="unexpected result"):
        registry.plan({"schema": "1.0", "model": "test.v1"})


def test_feasible_plugin_warns_without_mutating_original():
    original = ExtensionPlan(
        model="test.v1",
        unit="volume",
        total_units=2**53 - 1,
        status="feasible",
        trace=["custom calculation"],
        warnings=["review placement"],
    )

    class Feasible(Plugin[PluginRequest, ExtensionPlan]):
        def solve(self, scenario: PluginRequest) -> ExtensionPlan:
            return original

    registry = Registry()
    registry.register(Feasible("test.v1", PluginRequest, ExtensionPlan))
    for _ in range(2):
        checked = registry.plan({"schema": "1.0", "model": "test.v1"})
        assert checked.total_units == 2**53 - 1
        assert original.warnings == ["review placement"]
        assert checked.warnings[0] == "review placement"
        assert len(checked.warnings) == 2
        assert (
            "Built-in evidence and constraint checks did not run"
            in checked.warnings[-1]
        )


@pytest.mark.parametrize("units", [-1, 2**53, True, 0.1])
def test_extension_total_units_bounds(units: Any):
    with pytest.raises(ValidationError):
        ExtensionPlan(
            model="test.v1",
            unit="volume",
            total_units=units,
            status="illustrative",
            trace=["test"],
            warnings=[],
        )


def test_wire_validation_catches_unvalidated_plugin_updates():
    class Broken(Plugin[PluginRequest, ExtensionPlan]):
        def solve(self, scenario: PluginRequest) -> ExtensionPlan:
            base = ExtensionPlan(
                model=scenario.model,
                unit="volume",
                total_units=0,
                status="illustrative",
                trace=["test"],
                warnings=[],
            )
            return base.model_copy(update={"total_units": 2**53})

    with pytest.raises(ValidationError, match="total_units"):
        Broken("test.v1", PluginRequest, ExtensionPlan).run(
            {"schema": "1.0", "model": "test.v1"}
        )


def test_valid_but_changed_wire_data_rejected():
    from pydantic import field_serializer

    class Changed(ExtensionPlan):
        @field_serializer("total_units")
        def change(self, count: int) -> int:
            return count + 1

    class Broken(Plugin[PluginRequest, Changed]):
        def solve(self, scenario: PluginRequest) -> Changed:
            return Changed(
                model=scenario.model,
                unit="volume",
                total_units=0,
                status="illustrative",
                trace=["test"],
                warnings=[],
            )

    with pytest.raises(ValueError, match="round trip"):
        Broken("test.v1", PluginRequest, Changed).run(
            {"schema": "1.0", "model": "test.v1"}
        )
