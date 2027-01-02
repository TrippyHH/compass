"""仅供受信 BFF 读取聚合统计，以及 Memory 授权动作回放。"""

import asyncio
import hashlib
import json
import secrets
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from compass_agent.api.sessions import Runtime
from compass_agent.context_runtime.memory_provider import supply
from compass_agent.memory.client import MemoryClientScope, MemoryServiceClient
from compass_agent.memory.recent_prompts import window_stats
from compass_agent.runtime.entities import AgentMessage, AgentRun, AgentSession
from compass_agent.schemas import TrustedContext

router = APIRouter(prefix="/internal/v1/memory-ops", include_in_schema=False)


def identity(runtime, request):
    def header(key):
        values = request.headers.getlist("X-Compass-" + key)
        if len(values) != 1 or not values[0] or "," in values[0]:
            raise HTTPException(403, "invalid_delegation")
        return values[0]

    token = runtime.store.source_settings.memory_internal_token
    if not token or not secrets.compare_digest(token.encode(), header("Internal-Token").encode()):
        raise HTTPException(403, "forbidden")
    try:
        return MemoryClientScope(
            *(str(UUID(header(k + "-Id"))) for k in ("Tenant", "Workspace", "User"))
        )
    except ValueError:
        raise HTTPException(403, "invalid_delegation") from None


@router.get("/recent-prompts/stats")
def stats(runtime: Runtime, request: Request, response: Response):
    s = identity(runtime, request)
    response.headers["Cache-Control"] = "private, no-store"
    return window_stats(s)


class Replay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID | None = None
    user_id: UUID | None = None
    embedding_text: str | None = Field(None, max_length=500)
    query: str | None = Field(None, max_length=200)
    as_of: str | None = Field(None, pattern=r"^\d{4}-\d\d-\d\d$")


def original(engine, s, run_id):
    # 从当前会话归属和原始上下文共同确认主体，拒绝已删会话及跨工作区回放。
    with Session(engine) as db:
        pair = db.execute(
            select(AgentRun.config_snapshot, AgentMessage.public_content)
            .join(AgentSession, AgentSession.id == AgentRun.session_id)
            .join(AgentMessage, AgentMessage.run_id == AgentRun.id)
            .where(
                AgentRun.id == run_id,
                AgentRun.status == "completed",
                AgentSession.tenant_id == UUID(s.tenant),
                AgentSession.workspace_id == UUID(s.workspace),
                AgentSession.owner_user_id == UUID(s.user),
                AgentSession.deleted_at.is_(None),
                AgentSession.session_type == "chat",
                AgentMessage.role == "user",
                AgentMessage.channel == "conversation",
                AgentMessage.status == "completed",
            )
        ).one_or_none()
    if not pair or not pair[1]:
        raise HTTPException(404, "run_not_available")
    ctx = TrustedContext.model_validate(pair[0]["context"])
    if ctx.purpose != "chat" or MemoryClientScope.from_context(ctx) != s:
        raise HTTPException(403, "scope_changed")
    payload = pair[1] or {}
    return ctx, payload["text"]


@router.post("/supply-replay")
async def replay(runtime: Runtime, request: Request, body: Replay, response: Response):
    admin = identity(runtime, request)
    response.headers["Cache-Control"] = "private, no-store"
    settings = runtime.store.source_settings
    engine = runtime.store.engine
    if not body.user_id:
        raise HTTPException(422, "owner_required")
    scope = MemoryClientScope(admin.tenant, admin.workspace, str(body.user_id))
    if body.run_id:
        ctx, query = await asyncio.to_thread(original, engine, scope, body.run_id)
    elif body.query:
        query = body.query
        ctx = TrustedContext.model_validate(
            {
                "actor_user_id": scope.user,
                "purpose": "chat",
                "scope": {
                    "kind": "tenant",
                    "tenant_id": scope.tenant,
                    "workspace_id": scope.workspace,
                },
            }
        )
    else:
        raise HTTPException(422, "query_required")
    await runtime.access.check(ctx)
    from compass_agent.documents.embeddings import embed

    async def embedding(text):
        return (await embed(engine, settings, [text]))[0]

    client = MemoryServiceClient(
        scope, settings.memory_api_url, settings.memory_internal_token, version=2, embed=embedding
    )
    params = {"mode": "hybrid", "embedding": (await client.vector(query[:200], 0.25))[0]}
    ids = set()
    if body.as_of:
        params["as_of"] = body.as_of + "T00:00:00Z"
    else:
        _, info = supply(await client.preload(), datetime.now(UTC).date().isoformat())
        ids.update(i for v in info["sections"].values() for i in v["ids"])
    matches = await client.search(query[:200], **params)
    ids.update(m["id"] for m in matches["items"])
    value = json.dumps(
        [scope.tenant, scope.workspace, scope.user, str(body.run_id), query, body.as_of]
    )
    result = {
        "query_fingerprint": hashlib.sha256(value.encode()).hexdigest(),
        "supplied_ids": sorted(ids),
        "as_of": body.as_of,
    }
    if body.embedding_text:
        result["embedding"] = (await client.vector(body.embedding_text, 6))[0]
    await runtime.access.check(ctx)
    return result
