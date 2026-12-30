import logging
import os
import secrets
from typing import Literal
from uuid import UUID

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import repository
from .contracts import Preload, Results, Saved, Search, Write

app = FastAPI(title="Compass Memory", version="0.1.0")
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
def preload(request: Request) -> Preload:
    return repository.preload(request.state.scope)


@app.post(PREFIX + "/search")
def search(request: Request, body: Search) -> Results:
    return repository.search(request.state.scope, body)


@app.post(PREFIX + "/items")
def save(request: Request, body: Write) -> Saved:
    return repository.save(request.state.scope, body)


@app.delete(PREFIX + "/items/{item_id}")
def forget(request: Request, item_id: UUID) -> dict[str, bool]:
    if not repository.forget(request.state.scope, item_id):
        raise HTTPException(404, "memory_not_found")
    logger.info("memory_deleted item_id=%s", item_id)
    return {"deleted": True}
