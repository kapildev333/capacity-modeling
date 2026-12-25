"""Synthetic, one-second bucket replay. This sends no network traffic."""

import csv
import sys
from collections.abc import Iterator
from dataclasses import asdict, dataclass

ZONES = ("A", "B", "C")
USABLE = 80
TESTED = 100


@dataclass(frozen=True)
class Window:
    second: int
    event: str
    offline: str
    per_zone: int
    surviving: int
    offered_rps: int
    hottest_pod_rps: int
    above_reserve_rps: int
    above_tested_rps: int
    result: str


def distribute(count: int, slots: int) -> list[int]:
    """Exact round-robin counts for an integer request trace."""
    quotient, remainder = divmod(count, slots)
    return [quotient + int(i < remainder) for i in range(slots)]


def replay(per_zone: int, lost: str) -> Iterator[Window]:
    """One baseline and three failure buckets, no backlog between buckets."""
    if lost not in ZONES or not 1 <= per_zone <= 100:
        raise ValueError("Select A, B or C and 1–100 pods per zone")
    # In skew, the first remaining zone receives 60% of requests.
    for second, (event, offered) in enumerate(
        [("baseline", 1200), ("loss", 1200), ("skew", 1200), ("retries", 1320)]
    ):
        offline = lost if second else "none"
        zones = [zone for zone in ZONES if zone != offline]
        loads = [720, 480] if event == "skew" else distribute(offered, len(zones))
        pods = [n for load in loads for n in distribute(load, per_zone)]
        excess = sum(max(0, n - USABLE) for n in pods)
        overload = sum(max(0, n - TESTED) for n in pods)
        yield Window(
            second,
            event,
            offline,
            per_zone,
            len(pods),
            offered,
            max(pods),
            excess,
            overload,
            "overload"
            if overload
            else "reserve_breached"
            if excess
            else "within_budget",
        )


if __name__ == "__main__":
    writer = csv.DictWriter(
        sys.stdout, fieldnames=list(Window.__annotations__), lineterminator="\n"
    )
    writer.writeheader()
    for count in (8, 5):
        for zone in ZONES:
            for sample in replay(count, zone):
                writer.writerow(asdict(sample))
