"""Exercise the real Prometheus HTTP API locally with synthetic counter data."""

import math
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from capacity.telemetry import query_prometheus


class Metrics(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        # Slopes are 999 successful requests and one error per second.
        n = int(time.monotonic())
        lines = [
            f'http_requests_total{{code="200"}} {999 * n}',
            f'http_requests_total{{code="500"}} {n}',
            f'http_request_duration_seconds_bucket{{le="0.1"}} {900 * n}',
            f'http_request_duration_seconds_bucket{{le="0.2"}} {1000 * n}',
            f'http_request_duration_seconds_bucket{{le="+Inf"}} {1000 * n}',
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(("\n".join(lines) + "\n").encode())


def main() -> None:
    executable = shutil.which("prometheus")
    if not executable:
        raise SystemExit("Install Prometheus or put its binary on PATH")
    with (
        HTTPServer(("127.0.0.1", 0), Metrics) as metrics,
        tempfile.TemporaryDirectory() as folder,
    ):
        config = Path(folder) / "prometheus.yml"
        config.write_text(
            "global:\n  scrape_interval: 1s\n  scrape_timeout: 800ms\n"
            "scrape_configs:\n  - job_name: lab\n    static_configs:\n"
            f"      - targets: ['127.0.0.1:{metrics.server_port}']\n"
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            address = f"127.0.0.1:{sock.getsockname()[1]}"
        threading.Thread(target=metrics.serve_forever, daemon=True).start()
        proc = subprocess.Popen(
            [
                executable,
                f"--config.file={config}",
                f"--web.listen-address={address}",
                f"--web.external-url=http://{address}/",
                f"--storage.tsdb.path={folder}/data",
                "--log.level=error",
            ],
            cwd=folder,
        )
        try:
            for _ in range(30):
                if proc.poll() is not None:
                    raise RuntimeError("Prometheus exited early")
                time.sleep(1)
                try:
                    result = query_prometheus("http://" + address, job="lab")
                except ValueError:
                    continue
                # A partial five-minute window cannot verify absolute rates.
                assert math.isclose(result["error_fraction"], 0.001)
                assert math.isclose(result["p95_ms"], 150)
                print("Prometheus smoke check passed", result)
                return
            raise RuntimeError("No usable samples after 30 seconds")
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            metrics.shutdown()


if __name__ == "__main__":
    main()
