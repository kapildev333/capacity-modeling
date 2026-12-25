"""Explicit, instance-local model registration. No discovery on import or request."""

import re
from dataclasses import dataclass
from datetime import date
from importlib.metadata import PackageNotFoundError, distribution
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .core import Plan, Scenario, Status
from .core import plan as builtin_plan

GROUP = "capacity.models"
BUILTINS = ("http.v1", "worker.v1")
_TAG = re.compile(r"[a-z][a-z0-9_-]{0,62}\.v[1-9][0-9]{0,5}")


class PluginRequest(BaseModel):
    """Subclass with a literal model tag and explicit units for every quantity."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        frozen=True,
        validate_default=True,
        serialize_by_alias=True,
    )
    schema_version: Literal["1.0"] = Field(alias="schema")
    model: str


class ExtensionPlan(BaseModel):
    """Separate output envelope to preserve the closed v1 built-in wire contract."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        frozen=True,
        validate_default=True,
        serialize_by_alias=True,
    )
    schema_version: Literal["1.0"] = Field(default="1.0", alias="schema")
    model: str
    status: Status
    unit: str = Field(min_length=1, max_length=64)
    total_units: int = Field(ge=0, lt=2**53)
    trace: list[str] = Field(min_length=1)
    warnings: list[str]


@dataclass(frozen=True)
class Plugin[Input: PluginRequest, Output: ExtensionPlan]:
    """Trusted code supplies the classes and a pure solver."""

    name: str
    request: type[Input]
    result: type[Output]

    def solve(self, scenario: Input) -> Output:
        raise NotImplementedError

    def run(self, raw: dict[str, Any]) -> Output:
        data = self.request.model_validate(raw)
        result = self.solve(data)
        if not isinstance(result, self.result) or result.model != self.name:
            raise ValueError("plugin returned an unexpected result type or model")
        if result.status == "feasible":
            note = "Plugin assessed feasibility. Built-in evidence and constraint checks did not run."
            if note not in result.warnings:
                result = result.model_copy(
                    update={"warnings": [*result.warnings, note]}
                )
        # Validate the wire format too, including custom fields added by the plugin.
        checked = self.result.model_validate_json(result.model_dump_json(by_alias=True))
        if checked != result:
            raise ValueError("plugin output changed during JSON round trip")
        return checked


class Registry:
    """Local dispatch table. Only explicitly registered models can execute."""

    def __init__(self) -> None:
        self._plugins: dict[str, Plugin[Any, Any]] = {}

    def models(self) -> tuple[str, ...]:
        return (*BUILTINS, *sorted(self._plugins))

    def _check_name(self, name: str) -> None:
        if not isinstance(name, str) or not _TAG.fullmatch(name):
            raise ValueError("expected a versioned model name such as storage.v1")
        if name in self.models():
            raise ValueError("model already registered")

    def register(self, plugin: Plugin[Any, Any]) -> None:
        if not isinstance(plugin, Plugin):
            raise TypeError("expected a Plugin instance")
        self._check_name(plugin.name)
        for cls, base in (
            (plugin.request, PluginRequest),
            (plugin.result, ExtensionPlan),
        ):
            if not isinstance(cls, type) or not issubclass(cls, base):
                raise TypeError("invalid plugin contract")
        self._plugins[plugin.name] = plugin

    def load(self, package: str, model: str) -> None:
        """Import trusted code only from the named, already installed distribution.

        Both arguments must come from operator configuration, never a request.
        This is a trust boundary, not a sandbox or an installer.
        """
        self._check_name(model)
        if not re.fullmatch(r"[A-Za-z0-9]+(?:[._-]+[A-Za-z0-9]+)*", package):
            raise ValueError("expected an installed distribution name")
        try:
            dist = distribution(package)
        except PackageNotFoundError as exc:
            raise ValueError("plugin distribution is not installed") from exc
        entries = list(dist.entry_points.select(group=GROUP, name=model))
        if len(entries) != 1:
            raise ValueError("expected one matching entry point")
        plugin = entries[0].load()
        if not isinstance(plugin, Plugin) or plugin.name != model:
            raise ValueError("entry point must export the selected Plugin instance")
        self.register(plugin)

    def plan(
        self, raw: Scenario | dict[str, Any], *, as_of: date | None = None
    ) -> Plan | ExtensionPlan:
        if isinstance(raw, Scenario):
            return builtin_plan(raw, as_of=as_of)
        name = raw.get("model")
        if name in BUILTINS:
            return builtin_plan(raw, as_of=as_of)
        if not isinstance(name, str) or name not in self._plugins:
            raise ValueError("unknown model. Register trusted extensions explicitly")
        if as_of is not None:
            raise ValueError("as_of is only supported for built-in models")
        return self._plugins[name].run(raw)
