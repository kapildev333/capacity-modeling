"""Check integration scaffolding and cross-language wire contracts."""

import asyncio
import json
import secrets
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator

from capacity import batch, plan
from capacity.api import create_app
from capacity.cli import main
from capacity.client import Client, ClientError
from capacity.integration import KIT, doctor, init, schema
from capacity.io import MAX_BATCH, MAX_BODY

PROJECT = Path("examples/project.json").read_bytes()
DATA = json.loads(PROJECT)
HTTP = DATA["workloads"][0]["scenario"]
KEY = secrets.token_urlsafe(36)


def test_starter_is_portable(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CAPACITY_API_KEY", KEY)
    assert main(["init", "starter"]) == 0
    files = json.loads(capsys.readouterr().out)["created"]
    root = tmp_path / "starter"
    for name in files:
        assert KEY not in (root / name).read_text(encoding="utf-8")
    assert (root / "project.json").read_bytes() == PROJECT
    assert {p.name for p in (root / "schemas").iterdir()} == {
        "scenario.json",
        "plan.json",
        "manifest.json",
        "batch.json",
    }
    for key, item in [
        ("manifest", DATA),
        ("batch", batch(DATA)),
        ("scenario", HTTP),
        ("plan", plan(HTTP).model_dump(mode="json")),
    ]:
        contract = json.loads((root / "schemas" / f"{key}.json").read_bytes())
        Draft202012Validator.check_schema(contract)
        Draft202012Validator(contract).validate(item)
        assert main(["schema", key]) == 0
        assert json.loads(capsys.readouterr().out) == contract
    (root / "worker.json").write_text("existing")
    assert main(["init", "starter"]) == 2
    assert (root / "worker.json").read_text() == "existing"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["init", "empty"]) == 2
    assert not list(empty.iterdir())
    with pytest.raises(ValueError, match="outside the installed planner"):
        init(KIT / "new")
    assert main(["doctor"]) == 0
    assert not json.loads(capsys.readouterr().out)["remote_checked"]
    monkeypatch.delenv("CAPACITY_URL", raising=False)
    assert main(["doctor", "--remote"]) == 2
    assert "CAPACITY_URL" in capsys.readouterr().err


def test_starter_rejects_symlink_loop(tmp_path, capsys):
    loop = tmp_path / "loop"
    loop.symlink_to(loop, target_is_directory=True)
    assert main(["init", str(loop)]) == 2
    assert "Traceback" not in capsys.readouterr().err
    assert loop.is_symlink()


def test_starter_matches_source():
    assert (KIT / "project.json").read_bytes() == PROJECT
    for row in DATA["workloads"]:
        model = row["scenario"]["model"].split(".")[0]
        assert row["scenario"] == json.loads(
            Path(f"examples/{model}.json").read_bytes()
        )
    assert schema("openapi") == create_app(KEY).openapi()
    for route in ("/v1/batches", "/v1/plans"):
        errors = schema("openapi")["paths"][route]["post"]["responses"]["422"]
        assert "X-Validation-Errors-Truncated" in errors["headers"]
    assert schema("openapi")["paths"]["/v1/batches"]["post"]["security"] == [
        {"HTTPBearer": []}
    ]


def test_batch_cli(capsys):
    assert main(["plan", "examples/http.json", "--require-feasible"]) == 3
    assert json.loads(capsys.readouterr().out)["status"] == "illustrative"
    assert main(["batch", "examples/project.json"]) == 0
    assert json.loads(capsys.readouterr().out) == batch(DATA)
    proc = subprocess.run(
        [sys.executable, "-m", "capacity", "batch", "-", "--require-feasible"],
        input=PROJECT,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 3 and json.loads(proc.stdout) == batch(DATA)
    assert main(["batch", "examples/http.json"]) == 2


def test_batch_boundary():
    asyncio.run(check_batch_endpoint())


async def check_batch_endpoint():
    headers = {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(KEY)), base_url="http://test"
    ) as client:
        for data, credentials, status in [
            (PROJECT, {}, 401),
            (b'{"schema":"1.0","schema":"1.0"}', headers, 400),
            (b"x" * (MAX_BATCH + 1), headers, 413),
            (PROJECT.replace(b'"mail"', b'"checkout"'), headers, 422),
            (PROJECT.replace(b'"zones": 3', b'"zones": "secret-marker"'), headers, 422),
            (PROJECT + b" " * MAX_BODY, headers, 200),
        ]:
            reply = await client.post("/v1/batches", content=data, headers=credentials)
            assert reply.status_code == status
            assert b"secret-marker" not in reply.content
            if status == 200:
                assert reply.json() == batch(DATA)
        assert (
            await client.post(
                "/v1/plans", content=PROJECT + b" " * MAX_BODY, headers=headers
            )
        ).status_code == 413
        malformed = json.loads(PROJECT)
        malformed.update({f"extra{i}" + "z" * 200: i for i in range(150)})
        reply = await client.post("/v1/batches", json=malformed, headers=headers)
        assert reply.status_code == 422
        assert reply.headers["X-Validation-Errors-Truncated"] == "true"
        assert reply.json()["truncated"] is True
        errors = reply.json()["detail"]
        assert len(errors) == 100
        assert all(len(error["loc"][-1]) == 128 for error in errors)
        for bad in [{**HTTP, "z" * 129: 1}, {**HTTP, "model": "m" * 400}]:
            reply = await client.post("/v1/plans", json=bad, headers=headers)
            assert reply.status_code == 422 and len(reply.json()["detail"]) == 1
            assert reply.headers["X-Validation-Errors-Truncated"] == "true"
            assert reply.json()["truncated"] is True
            assert len(reply.json()["detail"][0]["msg"]) <= 256
        for count in (100, 101):
            bad = {**HTTP, **{f"extra{i}": i for i in range(count)}}
            reply = await client.post("/v1/plans", json=bad, headers=headers)
            assert reply.status_code == 422 and len(reply.json()["detail"]) == 100
            assert reply.json().get("truncated", False) == (count > 100)
            assert ("X-Validation-Errors-Truncated" in reply.headers) == (count > 100)


def responder(request: httpx.Request) -> httpx.Response:
    assert request.headers["authorization"] == "Bearer " + KEY
    payload = json.loads(request.content)
    if request.url.path == "/v1/plans":
        result = plan(payload).model_dump(mode="json", by_alias=True)
    else:
        assert request.url.path == "/v1/batches"
        result = batch(payload)
    return reply(json.dumps(result).encode())


def reply(
    data: bytes, status: int = 200, media: str = "application/json"
) -> httpx.Response:
    return httpx.Response(
        status, headers={"Content-Type": media}, stream=httpx.ByteStream(data)
    )


def mock_client(monkeypatch, handler):
    original = httpx.Client

    def make_client(**kw):
        assert kw["trust_env"] is False and kw["follow_redirects"] is False
        return original(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr(httpx, "Client", make_client)


def test_client_and_parity(monkeypatch):
    monkeypatch.setenv("CAPACITY_API_KEY", KEY)
    monkeypatch.setenv("CAPACITY_URL", "https://planner.invalid/")
    mock_client(monkeypatch, responder)
    assert doctor(True)["remote_checked"]
    with Client.from_env() as client:
        assert client.plan(HTTP) == plan(HTTP)
        assert client.batch(DATA).model_dump(mode="json") == batch(DATA)
        priced = json.loads(PROJECT)
        for item in priced["workloads"]:
            item["scenario"]["unit_hour_usd"] = 0.17
        assert client.batch(priced).total_cost_usd == 3971.2
        priced["workloads"][0]["scenario"]["hours"] = 1
        assert client.batch(priced).total_cost_usd is None
    with pytest.raises(ClientError, match="closed"):
        client.plan(HTTP)


@pytest.mark.parametrize(
    "origin",
    [
        "http://planner.invalid",
        "http://localhost",
        "http://0.0.0.0",
        "https://a:b@example.org",
        "https://example.org/x",
        "https://example.org?key=x",
        "http://127.0.0.1:0",
        "https://[invalid",
        "http://127.0.0.1:99999",
        "https://planner.invalid:bad",
    ],
)
def test_reject_origin(origin):
    with pytest.raises(ClientError):
        Client(origin, api_key=KEY)


def test_invalid_settings():
    with pytest.raises(ClientError):
        Client(api_key="short")
    with pytest.raises(ClientError):
        Client(api_key=KEY, timeout=float("nan"))


@pytest.mark.parametrize("status", [301, 302, 307, 400, 401, 403, 413, 422, 429, 503])
def test_http_errors_are_sanitized(monkeypatch, status):
    mock_client(monkeypatch, lambda _: reply(b"private-marker", status))
    with Client(api_key=KEY) as client, pytest.raises(ClientError) as info:
        client.plan(HTTP)
    assert info.value.status_code == status
    assert "private-marker" not in str(info.value) and KEY not in str(info.value)


@pytest.mark.parametrize(
    "payload",
    [
        b"invalid",
        b'{"schema":"2.0"}',
        b'{"schema":"1.0"}',
        b'{"schema":"1.0","schema":"1.0"}',
        plan(HTTP).model_dump_json().replace('"pod"', '"worker"').encode(),
        plan(HTTP).model_dump_json().replace("synthetic-lab-01", "other").encode(),
    ],
)
def test_invalid_plans(monkeypatch, payload):
    mock_client(monkeypatch, lambda _: reply(payload))
    with Client(api_key=KEY) as client, pytest.raises(ClientError):
        client.plan(HTTP)


def test_redirect_keeps_credentials_at_origin(monkeypatch):
    destinations = []

    def redirect(request):
        destinations.append(request.url.host)
        return httpx.Response(
            307, headers={"Location": "https://other.invalid/private-marker"}
        )

    mock_client(monkeypatch, redirect)
    with (
        Client(api_key=KEY) as client,
        pytest.raises(ClientError, match="HTTP 307") as err,
    ):
        client.plan(HTTP)
    assert destinations == ["127.0.0.1"]
    assert "private-marker" not in str(err.value)


def test_response_limits(monkeypatch):
    padded = plan(HTTP).model_dump_json(by_alias=True).encode().ljust(4 * MAX_BODY)
    mock_client(monkeypatch, lambda _: reply(padded))
    with Client(api_key=KEY) as client:
        assert client.plan(HTTP) == plan(HTTP)
        padded += b" "
        with pytest.raises(ClientError, match="size limit"):
            client.plan(HTTP)
        ticks = iter([0, 6])
        monkeypatch.setattr("capacity.client.monotonic", lambda: next(ticks))
        with pytest.raises(ClientError, match="timed out"):
            client.plan(HTTP)


def test_transport_limits(monkeypatch):
    def fail(request):
        raise httpx.ReadTimeout("private-marker")

    mock_client(monkeypatch, fail)
    with Client(api_key=KEY) as client:
        with pytest.raises(ClientError, match="timed out") as exc:
            client.plan(HTTP)
        assert "private-marker" not in str(exc.value)
        with pytest.raises(ClientError, match="size limit"):
            client._post("/v1/plans", b"x" * (MAX_BODY + 1), MAX_BODY)


def test_wrong_response_type(monkeypatch):
    mock_client(monkeypatch, lambda _: reply(b"{}", media="text/html"))
    with (
        Client(api_key=KEY) as client,
        pytest.raises(ClientError, match="uncompressed JSON"),
    ):
        client.plan(HTTP)


@pytest.mark.parametrize(
    "problem",
    [
        "missing",
        "status",
        "order",
        "totals",
        "counts",
        "cost",
        "hours",
        "unexpected price",
        "overflow",
    ],
)
def test_invalid_batches(monkeypatch, problem):
    response = batch(DATA)
    if problem == "missing":
        response.pop("workloads")
    if problem == "status":
        response["all_feasible"] = True
    if problem == "order":
        response["workloads"].reverse()
    if problem == "totals":
        response["total_units"]["pod"] = 0
    if problem == "counts":
        response["status_counts"]["infeasible"] = 1
    if problem == "hours":
        response["hours"] = None
    if problem == "cost":
        response["total_cost_usd"] = 1
    if problem == "unexpected price":
        response["workloads"][0]["plan"]["cost_usd"] = 1
    if problem == "overflow":
        for item in response["workloads"]:
            item["plan"]["cost_usd"] = 1e308
    mock_client(monkeypatch, lambda _: reply(json.dumps(response).encode()))
    with Client(api_key=KEY) as client, pytest.raises(ClientError):
        client.batch(DATA)
