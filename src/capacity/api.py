"""Stateless advisory HTTP adapter. No user-supplied URLs or file paths."""

import logging
import os
import secrets
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .batch import BatchResult, Manifest, batch
from .core import Plan, Scenario, plan
from .io import MAX_BATCH, MAX_BODY, parse_object

logger = logging.getLogger("uvicorn.error")
bearer = HTTPBearer(auto_error=False)
TRUNCATED = "X-Validation-Errors-Truncated"
MAX_ERRORS = 100
MAX_LOCATION = 128
MAX_MESSAGE = 256


class ValidationError(BaseModel):
    loc: list[Annotated[str, Field(max_length=MAX_LOCATION)] | int]
    msg: str = Field(max_length=MAX_MESSAGE)
    type: str


class HTTPValidationError(BaseModel):
    detail: list[ValidationError] = Field(max_length=MAX_ERRORS)
    truncated: bool = False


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
        limit = MAX_BATCH if scope["path"] == "/v1/batches" else MAX_BODY
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                await reject(
                    413,
                    "Manifest exceeds 1 MiB"
                    if limit == MAX_BATCH
                    else "Scenario exceeds 32 KiB",
                )
                return
            data.extend(chunk)
        body = bytes(data)
        try:
            parse_object(body, max_bytes=limit)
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
        # Bound diagnostics when an authenticated manifest contains many bad fields.
        failures = exc.errors()
        truncated = len(failures) > MAX_ERRORS
        errors = []
        for err in failures[:MAX_ERRORS]:
            loc = [
                part[:MAX_LOCATION] if isinstance(part, str) else part
                for part in err["loc"]
            ]
            msg = err["msg"][:MAX_MESSAGE]
            truncated = truncated or loc != list(err["loc"]) or msg != err["msg"]
            errors.append(ValidationError(loc=loc, msg=msg, type=err["type"]))
        body = HTTPValidationError(detail=errors, truncated=truncated)
        headers = {TRUNCATED: "true"} if truncated else {}
        return JSONResponse(
            body.model_dump(exclude_defaults=True), 422, headers=headers
        )

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    responses: dict[int | str, dict] = {
        400: {"description": "Invalid or ambiguous JSON"},
        401: {"description": "Missing or invalid bearer token"},
        413: {"description": "Request exceeds 32 KiB"},
        415: {"description": "Unsupported payload encoding"},
        422: {
            "model": HTTPValidationError,
            "description": "Invalid workload data. Later errors may be omitted if truncated.",
            "headers": {
                TRUNCATED: {
                    "description": "True when the error list or text was shortened.",
                    "schema": {"type": "boolean"},
                }
            },
        },
    }

    @app.post("/v1/plans", responses=responses)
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

    @app.post(
        "/v1/batches",
        responses={**responses, 413: {"description": "Manifest exceeds 1 MiB"}},
    )
    def create_batch(
        manifest: Manifest,
        _auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> BatchResult:
        """Plan independent workloads in order. Inspect each status and all_feasible."""
        result = BatchResult.model_validate(batch(manifest))
        logger.info(
            "batch workloads=%s all_feasible=%s",
            len(result.workloads),
            result.all_feasible,
        )
        return result

    return app
