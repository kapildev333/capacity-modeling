"""Rebuild a private, queryable study from tracked artifacts without generating traffic."""

import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from html import escape
from pathlib import Path
from typing import Any

from capacity.compare import compare
from capacity.simulation import simulate

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "labs" / "sample"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render(data: dict[str, Any]) -> str:
    rows = ""
    warnings = ""
    for case in data["compare"]["rows"]:
        for note in case["rollout_warnings"]:
            warnings += (
                f"<li><strong>{escape(case['name'])}</strong> · {escape(note)}</li>"
            )
        pods = case["warm_pods"]
        rows += (
            f"<tr><td>{escape(case['name'])}</td><td>{pods}</td>"
            f'<td><progress max="50" value="{pods}">{pods}</progress></td>'
            f"<td>&#36;{case['cost_usd']:,.2f}</td><td>{escape(case['warm_status'])}</td></tr>"
        )
    runs = ""
    for r in data["benchmark"]:
        runs += (
            f"<tr><td>{r['slots']}</td><td>{r['rate']}/s</td><td>{r['p95_ms_mean']:.1f} ms</td>"
            f"<td>{r['error_fraction_mean']:.1%}</td><td>{r['passed']}/{r['windows']}</td></tr>"
        )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Capacity · Reproducible study</title><style>
body{{max-width:860px;margin:6vh auto;padding:0 20px 50px;background:#f8faf9;color:#14383a;font:16px/1.55 system-ui}}
h1{{font-size:clamp(30px,5vw,48px);line-height:1.07;letter-spacing:-.04em;margin:18px 0}}
h2{{margin:36px 0 12px;letter-spacing:-.02em}}strong,small{{color:#007156}}
div{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;background:white;font-variant-numeric:tabular-nums}}
td,th{{border-bottom:1px solid #dce6e1;padding:12px;text-align:right;white-space:nowrap}}
th{{background:#103b3b;color:white}}th:first-child,td:first-child{{text-align:left}}
progress{{accent-color:#06775e;max-width:18vw}}@media print{{body{{font-size:12px}}table{{break-inside:avoid}}}}
</style>
<small>CAPACITY &nbsp; / &nbsp; LOCAL RESEARCH &nbsp; / &nbsp; SYNTHETIC WORKLOADS</small>
<h1>Can the service handle the peak?</h1>
<p>Two independent exercises. The first estimates checkout capacity. The second tests a separate quote service on loopback. Neither qualifies a deployment.</p>
<h2>01 &nbsp; What changes the required fleet?</h2>
<p>Warm pods at the configured price over {data["compare"]["hours"]:g} hours. An infeasible row still shows the calculated fleet. Inspect rollout limits in the companion JSON.</p>
<div><table><tr><th>Checkout case</th><th>Pods</th><th>Pods / 50</th><th>Cost</th><th>Warm status</th></tr>{rows}</table></div>
<ul>{warnings}</ul>
<p>Under four fictional demand and throughput pairs, the candidate fleet falls short in <strong>{data["risk"]["observed_shortfall_fraction"]:.0%}</strong> of the observations. Resampling those same pairs yields {data["risk"]["probability_shortfall"]:.2%}. It cannot reveal unseen risks.</p>
<h2>02 &nbsp; Did faster responses mean success?</h2>
<div><table><tr><th>Catalog slots</th><th>Offered</th><th>Mean p95</th><th>Errors</th><th>Passed</th></tr>{runs}</table></div>
<p>Window averages from the local experiment. Check latency and errors together. A fast rejection still counts as a failed request.</p>
<p>Local timing, short runs and sequential interventions limit what we can infer. Inspect the individual windows in <code>study.sqlite</code> before generalizing.</p></html>"""


def build(output: Path) -> None:
    paths = [
        ROOT / "uv.lock",
        *(
            ROOT / "examples" / "extensions" / f"{k}.json"
            for k in ("queue", "events", "risk", "compare")
        ),
    ]
    data: dict[str, Any] = {}
    for path in paths[1:]:
        source = json.loads(path.read_bytes())
        data[path.stem] = (compare if path.stem == "compare" else simulate)(source)
    rows = []
    windows = []
    for folder in (SAMPLE, SAMPLE / "control"):
        metadata = folder / "metadata.json"
        paths.append(metadata)
        meta = json.loads(metadata.read_bytes())
        slots = int(meta["demo"]["slots"])
        for name in ("raw.csv", "windows.csv", "summary.csv"):
            path = folder / name
            if digest(path) != meta["sha256"][name]:
                raise ValueError(f"benchmark digest mismatch for {name}")
            paths.append(path)
        with (folder / "summary.csv").open(encoding="utf8") as f:
            for r in csv.DictReader(f):
                rows.append(
                    {
                        "slots": slots,
                        "rate": int(r["rate"]),
                        "p95_ms_mean": float(r["p95_ms_mean"]),
                        "error_fraction_mean": float(r["error_fraction_mean"]),
                        "passed": int(r["passed"]),
                        "windows": int(r["windows"]),
                    }
                )
        with (folder / "windows.csv").open(encoding="utf8") as f:
            for r in csv.DictReader(f):
                windows.append(
                    (
                        slots,
                        int(r["rate"]),
                        int(r["trial"]),
                        float(r["p95_ms"]),
                        float(r["error_fraction"]),
                        r["verdict"],
                    )
                )
    output.mkdir(parents=True, exist_ok=False)
    data["benchmark"] = rows
    data["inputs"] = {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}
    data["python"] = sys.version.split()[0]
    with closing(sqlite3.connect(output / "study.sqlite")) as con, con:
        con.execute(
            "CREATE TABLE windows(slots INTEGER, rate INTEGER, trial INTEGER, p95_ms REAL, error_fraction REAL, verdict TEXT, PRIMARY KEY(slots,rate,trial))"
        )
        con.executemany("INSERT INTO windows VALUES(?,?,?,?,?,?)", windows)
        con.execute("CREATE TABLE results(name TEXT PRIMARY KEY, report TEXT NOT NULL)")
        con.executemany(
            "INSERT INTO results VALUES(?,?)",
            [(k, json.dumps(v, allow_nan=False)) for k, v in data.items()],
        )
    (output / "report.html").write_text(render(data), encoding="utf8")
    (output / "results.json").write_text(
        json.dumps(data, allow_nan=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        build(args.output)
    except FileExistsError:
        parser.error("select a new directory, existing results are preserved")
    print(args.output / "report.html")
