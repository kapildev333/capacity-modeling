"""Local-only cross of replica count, database slots and offered rate."""

import argparse
import csv
import random
import sys
from itertools import product

from .measure import run
from .service import Settings

# Fable's predictions, recorded before loading the service. Keys are
# (replicas, database slots), values are expected passes at 60 and 90/s.
PREDICTIONS = {
    (3, 1): (False, False),
    (4, 1): (False, False),
    (3, 2): (True, False),
    (4, 2): (True, True),
}
RATES = (60, 90)
SEED = 1729


def schedule() -> list[tuple[int, int, int, int]]:
    rng = random.Random(SEED)
    order = []
    for trial in (1, 2):
        block = list(product([trial], (3, 4), (1, 2), RATES))
        rng.shuffle(block)
        order.extend(block)
    return order


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--control",
        action="store_true",
        help="repeat the separate three-slot control at 90/s",
    )
    args = cli.parse_args()
    runs = [(trial, 3, 3, 90) for trial in (1, 2)] if args.control else schedule()
    writer = None
    invalid = False
    for trial, replicas, slots, rate in runs:
        prediction = (
            False if args.control else PREDICTIONS[replicas, slots][RATES.index(rate)]
        )
        row = {
            "trial": trial,
            "prediction": "pass" if prediction else "fail",
            **run(Settings(replicas=replicas, db_slots=slots), rate, 4),
        }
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
