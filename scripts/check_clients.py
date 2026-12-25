"""Exercise the generated starter against an isolated loopback planner."""

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from capacity import plan
from capacity.api import create_app
from capacity.integration import init


def verify(root: Path, origin: str, token: str) -> None:
    kit = root / "kit"
    init(kit)
    env = dict(
        os.environ,
        DOTNET_CLI_HOME=str(root),
        DOTNET_CLI_TELEMETRY_OPTOUT="1",
        DOTNET_NOLOGO="1",
        GOWORK="off",
        GOTOOLCHAIN="local",
        GOPROXY="off",
    )
    env.pop("CAPACITY_API_KEY", None)

    def build(cmd: list[str], cwd: Path = kit) -> None:
        subprocess.run(cmd, cwd=cwd, env=env, check=True, timeout=120)

    build(["node", "--test", "node/client.test.mjs"])
    (kit / "types.mts").write_text(
        'import { plan, type WorkerScenario } from "./node/client.mjs";\n'
        "declare const input: WorkerScenario;\n"
        "const seconds: number = (await plan(input)).details.drain_seconds;\n"
        "// @ts-expect-error HTTP fields must not appear on worker results\n"
        "(await plan(input)).details.surviving_pods;\n"
    )
    build(
        [
            "tsc",
            "--noEmit",
            "--strict",
            "--module",
            "NodeNext",
            "--target",
            "ES2022",
            "types.mts",
        ]
    )
    build(["go", "test", "./..."], kit / "go")
    build(["go", "build", "-o", str(kit / "goplan"), "./cmd/plan"], kit / "go")
    build(["javac", "--release", "17", "java/Plan.java"])
    build(
        [
            "dotnet",
            "build",
            "dotnet/Plan.csproj",
            "-c",
            "Release",
            "--nologo",
            "--source",
            ".",
        ]
    )
    env.update(CAPACITY_API_KEY=token, CAPACITY_URL=origin)
    build([sys.executable, "-m", "capacity", "doctor", "--remote"])
    http = json.loads((kit / "http.json").read_bytes())
    worker = json.loads((kit / "worker.json").read_bytes())
    for command in [
        ["node", "node/plan.mjs"],
        [str(kit / "goplan")],
        ["java", "-cp", "java", "Plan"],
        ["dotnet", "dotnet/bin/Release/net8.0/Plan.dll"],
    ]:

        def invoke(
            raw: bytes, key: str = token, cmd: list[str] = command
        ) -> subprocess.CompletedProcess[bytes]:
            return subprocess.run(
                cmd,
                check=False,
                input=raw,
                cwd=kit,
                env=env | {"CAPACITY_API_KEY": key},
                capture_output=True,
                timeout=20,
            )

        for scenario in (
            http,
            worker,
            {**http, "db_budget_qps": 1000},
            {**worker, "evidence": None},
        ):
            result = invoke(json.dumps(scenario).encode())
            assert result.returncode == 0 and json.loads(result.stdout) == plan(
                scenario
            ).model_dump(mode="json", by_alias=True)
        for request, key in [
            ({"model": "http.v1", "schema": "1.0"}, token),
            (http, secrets.token_urlsafe(36)),
        ]:
            failed = invoke(json.dumps(request).encode(), key)
            assert (
                failed.returncode
                and not failed.stdout
                and key.encode() not in failed.stderr
            )
        print(f"{Path(command[0]).name} parity and error handling passed")


def main() -> None:
    token = secrets.token_urlsafe(36)
    with socket.socket() as sock, tempfile.TemporaryDirectory() as tmp:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(token),
                log_level="warning",
                access_log=False,
                proxy_headers=False,
            )
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError("local planner did not start")
            verify(Path(tmp), f"http://127.0.0.1:{sock.getsockname()[1]}", token)
        finally:
            server.should_exit = True
            thread.join(5)


if __name__ == "__main__":
    main()
