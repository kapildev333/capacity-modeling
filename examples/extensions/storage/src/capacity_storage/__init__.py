"""Illustrative storage model packaged separately from the planner."""

from typing import Literal

from pydantic import Field

from capacity.plugins import ExtensionPlan, Plugin, PluginRequest


class StorageRequest(PluginRequest):
    model: Literal["storage.v1"]
    dataset_gib: int = Field(ge=0, le=10**9)
    usable_gib_per_volume: int = Field(ge=1, le=10**9)
    copies: int = Field(ge=1, le=32)


class StoragePlan(ExtensionPlan):
    model: Literal["storage.v1"]
    volumes_per_copy: int = Field(ge=0)


class Storage(Plugin[StorageRequest, StoragePlan]):
    def solve(self, scenario: StorageRequest) -> StoragePlan:
        size = scenario.usable_gib_per_volume
        count = (scenario.dataset_gib + size - 1) // size
        return StoragePlan(
            model="storage.v1",
            status="illustrative",
            unit="volume",
            total_units=count * scenario.copies,
            volumes_per_copy=count,
            trace=[
                f"ceil({scenario.dataset_gib} / {size}) × {scenario.copies} volumes"
            ],
            warnings=["Check throughput, failure domains and placement separately."],
        )


plugin = Storage("storage.v1", StorageRequest, StoragePlan)
