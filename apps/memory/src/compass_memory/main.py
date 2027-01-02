import asyncio
import logging
import os
import secrets
from contextlib import asynccontextmanager, suppress
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import maintenance, ops_routes, repository
from .contracts import (
    AsOf,
    Edit,
    Filters,
    Matches,
    Preferences,
    Preload,
    Recall,
    Results,
    Saved,
    Search,
    Write,
)


@asynccontextmanager
async def lifespan(app):
    task = None
    if os.getenv("COMPASS_MEMORY_MAINTENANCE_ENABLED", "true").lower() == "true" and os.getenv(
        "MEMORY_DATABASE_URL"
    ):
        task = asyncio.create_task(maintenance.loop())
    try:
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="Compass Memory", version="0.1.0", lifespan=lifespan)
app.include_router(ops_routes.router)
PREFIX = "/internal/v1/memory"
logger = logging.getLogger(__name__)


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    service: Literal["compass-memory"] = "compass-memory"
    stage: Literal["foundation"] = "foundation"


@app.middleware("http")
async def authenticate(request: Request, call_next):
    # 先认证后解析请求体。拒绝重复身份头，正文不得覆盖调用方作用域。
    if request.url.path.startswith(PREFIX):
        expected = os.getenv("MEMORY_INTERNAL_TOKEN", "")
        tokens = request.headers.getlist("X-Compass-Internal-Token")
        if (
            not expected
            or len(tokens) != 1
            or not secrets.compare_digest(tokens[0].encode(), expected.encode())
        ):
            return JSONResponse({"detail": "unauthorized"}, 401)
        scope = {}
        for key in ("tenant", "workspace", "user"):
            values = request.headers.getlist(f"X-Compass-{key}-Id")
            if (
                len(values) != 1
                or not values[0].strip()
                or len(values[0]) > 128
                or "," in values[0]
                or not values[0].isprintable()
            ):
                return JSONResponse({"detail": "invalid_scope"}, 403)
            scope[key] = values[0].strip()
        request.state.scope = scope
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, error: RequestValidationError):
    return JSONResponse({"detail": "invalid_memory_request"}, 422)


@app.exception_handler(psycopg.Error)
async def unavailable(request: Request, error: psycopg.Error):
    logger.warning("memory_database_unavailable type=%s", type(error).__name__)
    return JSONResponse({"detail": "memory_unavailable"}, 503)


@app.get("/healthz")
def health() -> Health:
    return Health()


@app.get("/readyz")
def readiness() -> Health:
    if not repository.ready():
        raise HTTPException(503, "memory_unavailable")
    return Health()


@app.get(PREFIX + "/preload")
def preload(request: Request, shared: bool = False) -> Preload:
    return repository.preload(request.state.scope, shared)


@app.post(PREFIX + "/search")
def search(request: Request, body: Search) -> Matches:
    return repository.search(request.state.scope, body)


@app.post(PREFIX + "/items")
def save(request: Request, body: Write) -> Saved:
    return repository.save(request.state.scope, body)


@app.get(PREFIX + "/items")
def items(request: Request, filters: Annotated[Filters, Query()]) -> Results:
    return repository.list_items(request.state.scope, filters)


@app.patch(PREFIX + "/items/{item_id}")
def edit(request: Request, item_id: UUID, body: Edit) -> Saved:
    return repository.update_item(request.state.scope, item_id, body)


@app.delete(PREFIX + "/items/{item_id}")
def forget(request: Request, item_id: UUID, undo: bool = False):
    return repository.forget(request.state.scope, item_id, undo=undo)


@app.get(PREFIX + "/settings")
def settings(request: Request):
    return repository.settings(request.state.scope)


@app.put(PREFIX + "/settings")
def toggle(request: Request, body: Preferences):
    return repository.settings(request.state.scope, body.auto_extract_enabled)


@app.get(PREFIX + "/recall/{item_id}", response_model_exclude_none=True)
def recall(request: Request, item_id: UUID, as_of: AsOf | None = None) -> Recall:
    from .search import detail

    with repository.connect() as db:
        return detail(db, request.state.scope, item_id, as_of)
