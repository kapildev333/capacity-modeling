"""Stateless advisory HTTP adapter. No user-supplied URLs or file paths."""

import logging
import os
import secrets
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .core import Plan, Scenario, plan
from .io import MAX_BODY, parse_object

logger = logging.getLogger("uvicorn.error")
bearer = HTTPBearer(auto_error=False)


class PlanBoundary:
    """Reject unauthorized, oversized or ambiguous requests before model binding."""

    def __init__(self, app: ASGIApp, token: str):
        self.app = app
        self.token = token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)

        async def reject(status: int, detail: str) -> None:
            headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
            await JSONResponse({"detail": detail}, status, headers)(
                scope, receive, send
            )

        creds = await bearer(request)
        if (
            len(request.headers.getlist("authorization")) != 1
            or not creds
            or not secrets.compare_digest(creds.credentials.encode(), self.token)
        ):
            await reject(401, "Valid bearer token required")
            return
        media = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if (
            media != "application/json"
            or request.headers.get("content-encoding", "identity") != "identity"
        ):
            await reject(415, "Send uncompressed application/json")
            return
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BODY:
                await reject(413, "Scenario exceeds 32 KiB")
                return
            data.extend(chunk)
        body = bytes(data)
        try:
            parse_object(body)
        except ValueError as exc:
            await reject(400, str(exc))
            return

        async def replay() -> Message:
            nonlocal body
            content, body = body, b""
            return {"type": "http.request", "body": content, "more_body": False}

        await self.app(scope, replay, send)


def create_app(token: str | None = None) -> FastAPI:
    token = os.getenv("CAPACITY_API_KEY") if token is None else token
    if (
        not token
        or len(token) < 32
        or len(set(token)) < 8
        or not token.isascii()
        or not token.isprintable()
        or " " in token
    ):
        raise RuntimeError(
            "Set CAPACITY_API_KEY to at least 32 printable ASCII characters without spaces and 8 distinct characters"
        )
    # OpenAPI describes the v1 wire contract, independent of the package release.
    app = FastAPI(
        title="Capacity planner", version="1.0.0", docs_url=None, redoc_url=None
    )
    app.add_middleware(PlanBoundary, token=token)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": err["loc"], "msg": err["msg"], "type": err["type"]}
            for err in exc.errors()
        ]
        return JSONResponse({"detail": errors}, 422)

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/v1/plans",
        responses={
            400: {"description": "Invalid or ambiguous JSON"},
            401: {"description": "Missing or invalid bearer token"},
            413: {"description": "Request exceeds 32 KiB"},
            415: {"description": "Unsupported payload encoding"},
        },
    )
    async def create_plan(
        scenario: Scenario,
        _auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Plan:
        """Calculate an advisory plan. Inspect status even on HTTP 200."""
        result = plan(scenario)
        logger.info(
            "plan model=%s status=%s units=%s",
            result.model,
            result.status,
            result.total_units,
        )
        return result

    return app
