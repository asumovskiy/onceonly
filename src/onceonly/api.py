import csv
import io
import json
import sqlite3
from asyncio import sleep
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .models import (
    InsufficientStock,
    KeyMismatch,
    Receipt,
    Reservation,
    RunDetail,
    RunSpec,
    RunSummary,
)
from .store import RunFull, Store, UnknownRun

STATIC = Path(__file__).with_name("static")
KEY = r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$"
REPLY_HEADERS = {
    "Idempotency-Replayed": {
        "schema": {"type": "boolean"},
        "description": "True when the server reused the original status and body.",
    },
    "X-Attempt-Number": {
        "schema": {"type": "integer"},
        "description": "Journal position in commit order, starting at one.",
    },
}


def _csv(run: dict) -> str:
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(
        [
            "number",
            "arrived_at",
            "key",
            "quantity",
            "outcome",
            "status",
            "reservation_id",
            "remaining",
            "elapsed_us",
            "delay_ms",
        ]
    )
    for row in run["attempts"]:
        writer.writerow(
            [
                row["number"],
                row["arrived_at"],
                row["key"],
                row["quantity"],
                row["outcome"],
                row["status"],
                row["response"].get("reservation_id", ""),
                row["remaining"],
                row["elapsed_us"],
                row["delay_ms"],
            ]
        )
    return out.getvalue()


def create_app(database: Path) -> FastAPI:
    store = Store(database)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store.initialize()
        yield

    app = FastAPI(
        title="OnceOnly", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"error": "cross_origin_request"}, status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(UnknownRun)
    async def not_found(_request: Request, _exc: UnknownRun):
        return JSONResponse({"error": "run_not_found"}, status_code=404)

    @app.exception_handler(RunFull)
    async def full(_request: Request, _exc: RunFull):
        return JSONResponse({"error": "attempt_limit"}, status_code=429)

    @app.exception_handler(sqlite3.OperationalError)
    async def unavailable(_request: Request, exc: sqlite3.OperationalError):
        if "locked" not in str(exc).lower():
            raise exc
        return JSONResponse({"error": "busy"}, status_code=503, headers={"Retry-After": "1"})

    @app.get("/api/health")
    def health():
        return {"service": "OnceOnly", "status": "ok"}

    @app.post("/api/runs", status_code=201, response_model=RunSummary)
    def start(spec: RunSpec):
        """Create an isolated inventory. The run ID also scopes the idempotency key."""
        return store.create(spec)

    @app.get("/api/runs", response_model=list[RunSummary])
    def history(limit: Annotated[int, Query(ge=1, le=100)] = 40):
        return store.history(limit)

    @app.get("/api/runs/{run_id}", response_model=RunDetail)
    def detail(run_id: str):
        return store.detail(run_id)

    @app.post(
        "/api/runs/{run_id}/reservations",
        status_code=201,
        response_model=Receipt,
        responses={
            201: {"description": "Created or replayed reservation", "headers": REPLY_HEADERS},
            409: {
                "description": "Insufficient stock or key reused with a different quantity",
                "model": InsufficientStock | KeyMismatch,
                "headers": REPLY_HEADERS,
            },
            404: {"description": "Unknown run"},
            429: {"description": "Run journal is full"},
            503: {"description": "Database busy. Retry with the same key."},
        },
    )
    async def reserve(
        request: Request,
        run_id: str,
        item: Reservation,
        key: Annotated[str, Header(alias="Idempotency-Key", pattern=KEY)],
    ) -> Response:
        """Reserve stock once per key. Exact retries return the original status and body."""
        if len(request.headers.getlist("Idempotency-Key")) != 1:
            raise HTTPException(422, "Provide exactly one Idempotency-Key")
        reply = await run_in_threadpool(store.reserve, run_id, key, item.quantity)
        if reply.delay_ms:
            # The simulated slow response must not hold the write lock or a worker thread.
            await sleep(reply.delay_ms / 1000)
        return Response(
            reply.body,
            status_code=reply.status,
            media_type="application/json",
            headers={
                "Idempotency-Replayed": str(reply.outcome == "replayed").lower(),
                "X-Attempt-Number": str(reply.number),
            },
        )

    @app.get(
        "/api/runs/{run_id}/export",
        response_model=RunDetail,
        responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
    )
    def export(run_id: str, format: Literal["json", "csv"] = "json"):
        run = store.detail(run_id)
        if format == "json":
            content, media_type = json.dumps(run, indent=2), "application/json"
        else:
            content, media_type = _csv(run), "text/csv"
        name = f"onceonly-{run['id'][:8]}.{format}"
        return Response(
            content,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="app")
    return app
