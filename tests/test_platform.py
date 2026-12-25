"""Local dashboard isolation, CLI integration and evidence-only drafting."""

import asyncio
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from capacity.cli import main
from capacity.dashboard import dashboard
from capacity.research import _binary, _completion, research, retrieve
from labs.reproduce import build


def test_loopback_dashboard():
    asyncio.run(check_dashboard())


async def check_dashboard():
    client = AsyncClient(
        transport=ASGITransport(app=dashboard(8765)), base_url="http://127.0.0.1:8765"
    )
    home = await client.get("/")
    assert home.status_code == 200
    assert home.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in home.headers["content-security-policy"]
    token = re.findall(r'name="session" content="([^"]+)"', home.text)[0]
    for path in ["/planner.css", "/planner.js"]:
        response = await client.get(path)
        assert response.is_success and token not in response.text
    for headers in [
        {"Host": "other.invalid"},
        {"Origin": "https://other.invalid"},
        {"Sec-Fetch-Site": "cross-site"},
    ]:
        assert (await client.get("/", headers=headers)).status_code == 403
    denied = await client.get(
        "/",
        headers=[
            ("Origin", "http://127.0.0.1:8765"),
            ("Origin", "https://foreign.invalid"),
        ],
    )
    assert denied.status_code == 403
    assert denied.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in denied.headers["content-security-policy"]
    data = json.loads(Path("examples/http.json").read_text())
    assert (await client.post("/v1/plans", json=data)).status_code == 401
    auth = {"Authorization": f"Bearer {token}"}
    assert (await client.post("/v1/plans", headers=auth, json=data)).json()[
        "total_units"
    ] == 24
    await client.aclose()
    async with AsyncClient(
        transport=ASGITransport(app=dashboard(8765)), base_url="http://127.0.0.1:8765"
    ) as other:
        assert (
            await other.post("/v1/plans", headers=auth, json=data)
        ).status_code == 401


def test_replay(tmp_path, capsys):
    folder = tmp_path / "study"
    build(folder)
    with pytest.raises(FileExistsError):
        build(folder)
    with closing(sqlite3.connect(folder / "study.sqlite")) as db:
        assert db.execute("select count(*) from windows").fetchone() == (12,)
        report = json.loads(
            db.execute("select report from results where name='compare'").fetchone()[0]
        )
    assert main(["compare", "examples/extensions/compare.json"]) == 0
    assert report == json.loads(capsys.readouterr().out)
    assert "44.4%" in (folder / "report.html").read_text()
    assert "11 slots per zone" in (folder / "report.html").read_text()


def test_serve(monkeypatch):
    calls = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: calls.append(kw))
    assert main(["dashboard"]) == 0
    assert calls[0]["host"] == "127.0.0.1" and not calls[0]["proxy_headers"]
    assert main(["dashboard", "--port", "80"]) == 2


def test_retrieval_bounds(tmp_path):
    doc = tmp_path / "test.md"
    doc.write_text("# Title\none\n## Queue\nservice time\n")
    assert retrieve("queue", [doc])["E1"]["lines"] == [3, 4]
    assert research("errors", [doc], tmp_path / "absent.gguf")["status"] == "no_matches"
    with pytest.raises(ValueError, match="GGUF|gguf"):
        research("queue", [doc], doc)
    with pytest.raises(ValueError, match="specific"):
        retrieve("how", [doc])
    with pytest.raises(ValueError, match="supply local"):
        retrieve("queue", [tmp_path / "missing"])
    doc.write_bytes(b"q" * 262145)
    with pytest.raises(ValueError, match="256"):
        retrieve("queue", [doc])
    doc.write_text("queue\n" * 12006)
    with pytest.raises(ValueError, match="too many"):
        retrieve("queue", [doc])


def test_offline_assistant(tmp_path, monkeypatch):
    model = tmp_path / "sample.gguf"
    model.touch()
    answer = b'{"source":"E1","next_test":"Change throughput?"} [end of text]\n'

    def completion(cmd, folder):
        assert "--offline" in cmd and Path(cmd[0]).is_absolute()
        assert "law" not in " ".join(cmd)
        assert "law" in Path(cmd[cmd.index("-f") + 1]).read_text()
        if not answer:
            raise FileNotFoundError
        return answer

    monkeypatch.setenv("CAPACITY_LLAMA", sys.executable)
    monkeypatch.setattr("capacity.research._completion", completion)

    def run():
        return research("Little’s law", [Path("docs/research.md")], model)

    result = run()
    assert result["draft"]["passage"] == result["evidence"]["E1"]["excerpt"]
    assert "average occupancy" in result["draft"]["passage"]
    answer = b'{"source":"unknown","next_test":"Other?"}'
    assert run()["draft"]["source"] is None
    answer = b'{"source":"E99","next_test":"Other?"}'
    with pytest.raises(ValueError, match="invalid draft"):
        run()
    answer = b""
    with pytest.raises(ValueError, match="local generation"):
        run()


def test_binary_and_completion(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPACITY_LLAMA", "relative")
    with pytest.raises(ValueError, match="absolute"):
        _binary()
    monkeypatch.delenv("CAPACITY_LLAMA")
    monkeypatch.setenv("PATH", ".")
    with pytest.raises(ValueError, match="install"):
        _binary()
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr("shutil.which", lambda *a, **kw: sys.executable)
    assert Path(_binary()).samefile(sys.executable)

    def launch(script):
        return _completion([sys.executable, "-c", script], str(tmp_path))

    assert launch("print(1)").strip() == b"1"
    with pytest.raises(ValueError, match="32 KiB"):
        launch("print('x'*100000)")
    with pytest.raises(subprocess.SubprocessError):
        launch("raise SystemExit(3)")


def test_cli_platform(capsys):
    assert (
        main(["compare", "examples/extensions/compare.json", "--as-of", "2026-01-01"])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["rows"][0]["warm_pods"] == 15
    assert main(["simulate", "examples/extensions/queue.json"]) == 0
    assert json.loads(capsys.readouterr().out)["stable"]
    assert main(["research", "Little's law", "docs/research.md"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "matches"
    assert (
        main(
            [
                "validate",
                "examples/evidence/pilot.json",
                "--policy",
                "examples/evidence/research-policy.json",
            ]
        )
        == 3
    )
    assert not json.loads(capsys.readouterr().out)["pass"]
    telemetry = ["telemetry", "--otel", "examples/evidence/otel.json"]
    assert main(telemetry + ["--service", "checkout"]) == 0
    assert main(telemetry + ["--job", "a"]) == 2
    assert main(["telemetry", "--snapshot", "x", "--service", "a"]) == 2
