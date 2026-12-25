"""Cross-check all public clients against the same examples."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator

from capacity import Plan, Scenario, plan
from capacity.api import create_app
from capacity.cli import main

TOKEN = "test-only-key-0123456789ABCDEF0123456789"
HEADERS = {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}
HTTP = Path("examples/http.json").read_bytes()


def request(data: bytes, headers: dict[str, str] | None = None) -> httpx.Response:
    async def post() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(TOKEN)), base_url="http://test"
        ) as client:
            return await client.post(
                "/v1/plans",
                content=data,
                headers=HEADERS if headers is None else headers,
            )

    return asyncio.run(post())


@pytest.mark.parametrize(("filename", "count"), [("http", 24), ("worker", 8)])
def test_parity(filename, count, capsys):
    path = Path(f"examples/{filename}.json")
    raw = path.read_bytes()
    scenario = json.loads(raw)
    expected = plan(scenario).model_dump(mode="json", by_alias=True)
    assert expected["total_units"] == count
    assert main(["plan", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == expected
    stdin = subprocess.run(
        [sys.executable, "-m", "capacity", "plan", "-"],
        input=raw,
        capture_output=True,
        check=True,
    )
    assert json.loads(stdin.stdout) == expected
    assert request(raw).json() == expected
    for command, model, doc in (
        ("scenario", Scenario, scenario),
        ("plan", Plan, expected),
    ):
        assert main(["schema", command]) == 0
        schema = json.loads(capsys.readouterr().out)
        assert schema == json.loads(Path(f"contracts/v1/{command}.json").read_text())
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(doc)
        assert (
            model.model_validate_json(json.dumps(doc)).model_dump(
                mode="json", by_alias=True, exclude_unset=True
            )
            == doc
        )


def test_unavailable_database():
    body = json.loads(HTTP) | {"db_budget_qps": 1000}
    resp = request(json.dumps(body).encode())
    assert resp.status_code == 200
    assert resp.json()["status"] == "infeasible"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (b"{}", 422),
        (b"null", 400),
        (b'{"a":1,"a":2}', 400),
        (b"{", 400),
        (b'{"x":NaN}', 400),
        (b'{"x":1e900}', 400),
        (b'{"x":"\\ud800"}', 400),
        (b"x" * 32769, 413),
        (b"[" * 1500 + b"]" * 1500, 400),
    ],
)
def test_reject_inputs(body, status):
    assert request(body).status_code == status


def test_auth_and_redaction(monkeypatch):
    monkeypatch.delenv("CAPACITY_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        create_app()
    with pytest.raises(RuntimeError):
        create_app("weak")
    assert request(HTTP, {}).status_code == 401
    assert request(HTTP, {"Authorization": "Bearer wrong"}).status_code == 401
    assert request(HTTP, HEADERS | {"Content-Type": "text/plain"}).status_code == 415
    assert request(HTTP, HEADERS | {"Content-Encoding": "gzip"}).status_code == 415
    error = request(json.dumps(json.loads(HTTP) | {"zones": "private-data"}).encode())
    assert error.status_code == 422 and "private-data" not in error.text
    assert "zones" in error.text


def test_openapi():
    schema = create_app(TOKEN).openapi()
    op = schema["paths"]["/v1/plans"]["post"]
    assert op["security"] == [{"HTTPBearer": []}]
    assert "application/json" in op["requestBody"]["content"]
    assert "Scenario" in schema["components"]["schemas"]


def test_bad_cli(capsys, tmp_path):
    path = tmp_path / "scenario"
    for data in (b"{}", b'{"q":1,"q":2}', b"1" * 33000):
        path.write_bytes(data)
        assert main(["plan", str(path)]) == 2
        captured = capsys.readouterr()
        assert not captured.out and captured.err
    assert main(["telemetry", "--endpoint", "http://example.invalid"]) == 2
    assert main(["telemetry", "--snapshot", "a", "--job", "b"]) == 2


def test_offline_cli(capsys):
    assert main(["plan", "examples/http.json", "--text"]) == 0
    assert "24 × pod" in capsys.readouterr().out
    assert main(["forecast", "examples/evidence/peaks.csv"]) == 0
    assert json.loads(capsys.readouterr().out)["peak_rps"] > 0
    assert main(["telemetry", "--snapshot", "examples/evidence/prometheus.json"]) == 0
    assert json.loads(capsys.readouterr().out)["throughput_rps"] > 0
    assert main(["validate", "examples/evidence/pilot.json"]) == 3
    assert not json.loads(capsys.readouterr().out)["pass"]
