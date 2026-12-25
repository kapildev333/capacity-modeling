"""Temporary, loopback-only planner UI. Separate from the production API factory."""

import secrets
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI

ASSETS = Path(__file__).with_name("web")


def dashboard(port: int) -> "FastAPI":
    from fastapi import Request, Response
    from fastapi.responses import HTMLResponse
    from starlette.middleware.base import RequestResponseEndpoint

    from .api import create_app

    key = secrets.token_urlsafe(36)
    app = create_app(key)
    host = f"127.0.0.1:{port}"

    @app.middleware("http")
    async def local_only(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        if (
            request.headers.getlist("host") != [host]
            or request.headers.getlist("origin") not in ([], [f"http://{host}"])
            or request.headers.getlist("sec-fetch-site")
            not in ([], ["none"], ["same-origin"])
        ):
            response = Response(status_code=403)
        else:
            response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
            }
        )
        return response

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        return HTMLResponse(
            (ASSETS / "index.html")
            .read_text(encoding="utf-8")
            .replace("__SESSION__", key)
        )

    @app.get("/planner.js", include_in_schema=False)
    def script() -> Response:
        return Response(
            (ASSETS / "planner.js").read_bytes(), media_type="text/javascript"
        )

    @app.get("/planner.css", include_in_schema=False)
    def style() -> Response:
        return Response((ASSETS / "planner.css").read_bytes(), media_type="text/css")

    return app


def serve(port: int) -> None:
    if not 1024 <= port <= 65535:
        raise ValueError("port must be between 1024 and 65535")
    try:
        import uvicorn

        app = dashboard(port)
    except ImportError as exc:
        raise ValueError("install the api extra to use the dashboard") from exc
    print(
        f"Open http://127.0.0.1:{port} in your browser. Ctrl-C stops this session.",
        flush=True,
    )
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=port,
        proxy_headers=False,
        access_log=False,
        log_level="warning",
    )
