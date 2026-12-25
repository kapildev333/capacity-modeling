"""One event loop modeling an application tier and a shared database."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import perf_counter

from fastapi import FastAPI, HTTPException


@dataclass
class Gauge:
    """Compute time-weighted mean occupancy across an isolated run."""

    active: int = 0
    peak: int = 0
    area: float = 0
    start: float | None = None
    last: float = 0

    def change(self, delta: int, now: float) -> None:
        if self.start is None:
            self.start = now
        self.area += (now - self.last) * self.active
        self.last = now
        self.active += delta
        self.peak = max(self.peak, self.active)

    @property
    def seconds(self) -> float:
        return self.last - self.start if self.start is not None else 0


@dataclass
class Wait:
    """Time spent seeking a slot, counting cancelled waits up to cancellation."""

    attempts: int = 0
    seconds: float = 0

    @asynccontextmanager
    async def acquire(self, gate: asyncio.Semaphore) -> AsyncIterator[None]:
        self.attempts += 1
        start = perf_counter()
        try:
            await gate.acquire()
        finally:
            self.seconds += perf_counter() - start
        try:
            yield
        finally:
            gate.release()

    @property
    def mean_ms(self) -> float:
        return self.seconds * 1000 / self.attempts if self.attempts else 0


@dataclass(frozen=True)
class Settings:
    replicas: int
    db_slots: int = 1
    app_ms: int = 20
    db_ms: int = 20
    timeout_ms: int = 300

    def __post_init__(self) -> None:
        if (
            min(self.replicas, self.db_slots, self.app_ms, self.db_ms, self.timeout_ms)
            < 1
        ):
            raise ValueError("Capacity, delays and timeout must be positive.")


def make_app(config: Settings) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    workers = asyncio.Semaphore(config.replicas)
    pool = asyncio.Semaphore(config.db_slots)
    requests = Gauge()
    busy = Gauge()
    db = Gauge()
    app_wait, db_wait = Wait(), Wait()

    @app.get("/stats")
    async def stats() -> dict[str, float]:
        # Read after the last response to avoid censoring slow requests.
        if requests.active or not requests.seconds:
            raise HTTPException(409, "No complete window")
        return {
            "app_attempts": app_wait.attempts,
            "db_attempts": db_wait.attempts,
            "app_wait_ms": app_wait.mean_ms,
            "db_wait_ms": db_wait.mean_ms,
            "observed_seconds": requests.seconds,
            "mean_active": requests.area / requests.seconds,
            "peak_active": requests.peak,
            "app_busy": busy.area / (config.replicas * requests.seconds),
            "db_busy": db.area / (config.db_slots * requests.seconds),
        }

    @app.get("/job")
    async def job() -> dict[str, bool]:
        requests.change(1, perf_counter())
        try:
            # The application holds its slot during the database round trip.
            async with (
                asyncio.timeout(config.timeout_ms / 1000),
                app_wait.acquire(workers),
            ):
                busy.change(1, perf_counter())
                try:
                    await asyncio.sleep(config.app_ms / 1000)
                    async with db_wait.acquire(pool):
                        db.change(1, perf_counter())
                        try:
                            await asyncio.sleep(config.db_ms / 1000)
                        finally:
                            db.change(-1, perf_counter())
                finally:
                    busy.change(-1, perf_counter())
        except TimeoutError as exc:
            raise HTTPException(503, "Synthetic overload") from exc
        finally:
            requests.change(-1, perf_counter())
        return {"ok": True}

    return app
