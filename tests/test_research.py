import asyncio
import csv
import json
import re
from pathlib import Path

import pytest

from labs import factorial, research
from labs.measure import classify
from labs.service import Wait

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/research"


def test_source_packet_and_adjudication():
    notes = research.cards()
    assert len([x for x in notes if x.startswith("P")]) == 10
    assert len([x for x in notes if x.startswith("B")]) == 6
    assert {s for _, s in research.KEY.values() if s} <= notes.keys()
    for k, body in notes.items():
        if k != "D01":
            assert "](https://" in body
    first = research.packet(original=True)
    final = research.packet()
    assert "185 ms" in final and "185 ms" not in first
    assert '"label":' not in final
    assert research.score((EXAMPLES / "original.json").read_bytes())["review_ids"] == [
        "Q3",
        "Q12",
    ]
    exact = research.score((EXAMPLES / "clarified.json").read_bytes())
    assert exact["exact_label_and_source"] == 12 and exact["correct_abstentions"] == 4


@pytest.mark.parametrize(
    "problem", ["foreign", "missing", "duplicate", "extra", "too_big"]
)
def test_reject_invalid_research_answers(problem):
    answers = json.loads((EXAMPLES / "clarified.json").read_text())
    if problem == "foreign":
        answers["Q1"]["evidence"] = "P97"
    elif problem == "missing":
        del answers["Q2"]
    elif problem == "extra":
        answers["Q13"] = answers["Q1"]
    raw = json.dumps(answers).encode()
    if problem == "duplicate":
        raw = b'{"Q1": null,' + raw[1:]
    if problem == "too_big":
        raw += b" " * 32769
    with pytest.raises(ValueError):
        research.score(raw)


def test_research_cli(monkeypatch, capsys):
    for sample, exit_code in [("original", 1), ("clarified", 0)]:
        monkeypatch.setattr(
            "sys.argv", ["research", "score", str(EXAMPLES / f"{sample}.json")]
        )
        assert research.main() == exit_code
        assert json.loads(capsys.readouterr().out)["questions"] == 12


def test_recorded_observations_match_schedule_and_visualization():
    data: dict[str, dict[str, list[list[float]]]] = {}
    for filename in ("factorial", "control"):
        with (ROOT / "labs" / f"{filename}.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        schedule = (
            factorial.schedule()
            if filename == "factorial"
            else [(1, 3, 3, 90), (2, 3, 3, 90)]
        )
        assert len(rows) == len(schedule)
        for row, case in zip(rows, schedule, strict=True):
            assert (
                tuple(
                    int(row[k]) for k in ("trial", "replicas", "db_slots", "target_rps")
                )
                == case
            )
            _, replicas, slots, rate = case
            metrics = {
                k: float(v)
                for k, v in row.items()
                if k not in ("verdict", "prediction")
            }
            assert classify(metrics, rate * 4) == row["verdict"] == row["prediction"]
            assert (
                0 < metrics["db_attempts"] <= metrics["app_attempts"] == metrics["sent"]
            )
            assert metrics["db_wait_ms"] >= 0 and metrics["app_wait_ms"] >= 0
            if filename == "factorial":
                assert factorial.PREDICTIONS[replicas, slots][
                    factorial.RATES.index(rate)
                ] == (row["prediction"] == "pass")
                data.setdefault(str(rate), {}).setdefault(
                    str(replicas) + str(slots), []
                ).append(
                    [metrics[k] for k in ("p95_ms", "error_fraction", "goodput_rps")]
                )
    html = (ROOT / "labs/research.html").read_text()
    match = re.search(r"const observations = (.*);", html)
    assert match and json.loads(match[1]) == data


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_timeout_does_not_release_an_unacquired_slot(anyio_backend):
    gate = asyncio.Semaphore(0)
    waits = Wait()
    assert waits.mean_ms == 0
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.005), waits.acquire(gate):
            pytest.fail("unexpected slot")
    assert gate.locked() and waits.attempts == 1 and waits.mean_ms > 0
    gate.release()
    async with waits.acquire(gate):
        assert gate.locked()
    assert not gate.locked() and waits.attempts == 2
