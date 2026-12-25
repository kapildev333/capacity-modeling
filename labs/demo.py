"""Two independent loopback HTTP servers with a shared catalog bottleneck."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

import httpx
from fastapi import FastAPI, HTTPException

from .measure import serve_app

CATALOG_MS = 30
FRONTEND_MS = 8
QUEUE_MS = 120


def catalog(slots: int) -> FastAPI:
    app = FastAPI()
    workers = asyncio.Semaphore(slots)

    @app.get("/price")
    async def price() -> dict[str, int]:
        # Shed requests after a bounded wait. Already admitted work can finish.
        try:
            async with asyncio.timeout(QUEUE_MS / 1000):
                await workers.acquire()
        except TimeoutError as exc:
            raise HTTPException(503, "Catalog busy") from exc
        try:
            await asyncio.sleep(CATALOG_MS / 1000)
            return {"cents": 700}
        finally:
            workers.release()

    return app


def frontend(catalog_port: int) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
            app.state.client = client
            yield

    app = FastAPI(lifespan=lifespan)
    url = f"http://127.0.0.1:{catalog_port}/price"

    @app.get("/quote")
    async def quote() -> dict[str, int]:
        await asyncio.sleep(FRONTEND_MS / 1000)
        try:
            response = await app.state.client.get(url)
        except httpx.HTTPError as exc:
            raise HTTPException(502, "Catalog unavailable") from exc
        if response.status_code != 200:
            raise HTTPException(503, "Quote unavailable")
        return {"total_cents": response.json()["cents"] * 2}

    return app


@contextmanager
def demo(slots: int) -> Iterator[str]:
    with serve_app(catalog(slots)) as port, serve_app(frontend(port)) as entry:
        yield f"http://127.0.0.1:{entry}/quote"
