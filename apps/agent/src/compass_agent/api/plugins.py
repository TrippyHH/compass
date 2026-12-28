"""插件控制面。用途由可信 BFF 签发，不接受请求体声明身份。"""

from uuid import UUID

from fastapi import APIRouter, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from compass_agent.api.mcp import Repository, endpoint_policy
from compass_agent.api.models import Context, require
from compass_agent.models.errors import ModelError
from compass_agent.plugins.admission import run_plugin_quality_gate
from compass_agent.plugins.catalog_service import (
    Item,
    connection_view,
    fail,
    item_view,
    owned,
    personal,
    reviewable,
    save_connection,
    save_draft,
    transition,
    visible,
)
from compass_agent.schemas import (
    McpConnectionDelete,
    ModelErrorResponse,
    PluginConnection,
    PluginConnectionInput,
    PluginConnections,
    PluginDraft,
    PluginItem,
    PluginList,
    PluginOperation,
    PluginProbe,
    PluginReport,
)
from compass_agent.settings import get_settings
from compass_agent.tools.mcp.entities import McpConnection
from compass_agent.tools.mcp.repository import owner_key

router = APIRouter(
    prefix="/v1/plugins",
    tags=["plugins"],
    responses={s: {"model": ModelErrorResponse} for s in (401, 403, 404, 409, 422, 503)},
)


def user(context):
    require(context, {"plugin_use"}, "tenant")
    return owner_key(context)


@router.get("/marketplace", response_model=PluginList)
def marketplace(context: Context, repo: Repository):
    owner = user(context)
    with Session(repo.engine) as tx:
        active = {r.catalog_item_id: r.id for r in tx.scalars(repo.query(owner))}
        return PluginList(
            items=[
                item_view(context, r, active.get(r.id))
                for r in tx.scalars(
                    select(Item)
                    .where(visible(owner[0]), Item.status == "published")
                    .order_by(Item.name)
                )
            ]
        )


@router.get("/connections", response_model=PluginConnections)
def connections(context: Context, repo: Repository):
    owner = user(context)
    with Session(repo.engine) as tx:
        published = set(
            tx.scalars(select(Item.id).where(Item.status == "published", visible(owner[0])))
        )
        items = [
            connection_view(repo, r, not r.catalog_item_id or r.catalog_item_id in published)
            for r in tx.scalars(repo.query(owner).order_by(McpConnection.name))
        ]
    active = [r for r in items if r.enabled and r.available]
    tools = [
        (r, t)
        for r in active
        if r.last_check
        for t in r.last_check.tools
        if r.selected_tools == "all" or t.name in r.selected_tools
    ]
    size = sum(t.declaration_bytes for _, t in tools)
    # 个人页尚未选定场景，用最近一次探测的声明大小预估。实际节省量以 Run 轨迹为准。
    settings = get_settings()
    autos = [t for r, t in tools if r.loading_mode == "auto"]
    auto_deferred = (
        len(autos) > settings.compass_tool_search_eager_limit
        or sum(t.declaration_bytes for t in autos) > settings.compass_tool_search_eager_bytes
    )
    saved = sum(
        t.declaration_bytes
        for r, t in tools
        if r.loading_mode == "deferred" or (r.loading_mode == "auto" and auto_deferred)
    )
    if settings.compass_tool_search_mode != "auto":
        saved = size if settings.compass_tool_search_mode == "always" else 0
    return PluginConnections(
        items=items,
        enabled_count=len(active),
        tool_count=len(tools),
        saved_pct=round(100 * saved / max(1, size)),
    )


@router.post("/connections", response_model=PluginConnection, status_code=201)
async def create_connection(context: Context, repo: Repository, command: PluginConnectionInput):
    return await save_connection(repo, user(context), command, endpoint_policy())


@router.patch("/connections/{connection_id}", response_model=PluginConnection)
async def update_connection(
    connection_id: UUID, context: Context, repo: Repository, command: PluginConnectionInput
):
    return await save_connection(repo, user(context), command, endpoint_policy(), connection_id)


@router.delete("/connections/{connection_id}", status_code=204)
def delete_connection(
    connection_id: UUID, context: Context, repo: Repository, command: McpConnectionDelete
):
    repo.delete(user(context), connection_id, command.revision)
    return Response(status_code=204)


@router.post("/connections/probe", response_model=PluginReport)
async def probe(context: Context, repo: Repository, command: PluginProbe):
    owner = user(context)
    if command.connection_id:
        with Session(repo.engine) as tx:
            rev = personal(tx, repo, owner, command.connection_id).revision
        return (
            await save_connection(
                repo,
                owner,
                PluginConnectionInput(revision=rev),
                endpoint_policy(),
                command.connection_id,
                probe=True,
            )
        ).last_check
    if not command.endpoint:
        fail()
    return await run_plugin_quality_gate(
        command.endpoint, command.auth_type, command.token, endpoint_policy()
    )


@router.get("/catalog", response_model=PluginList)
def catalog(context: Context, repo: Repository):
    if context.purpose not in {"plugin_use", "plugin_review"}:
        raise ModelError("forbidden", 403)
    with Session(repo.engine) as tx:
        return PluginList(
            items=[
                item_view(context, r)
                for r in tx.scalars(select(Item).order_by(Item.updated_at.desc()))
                if owned(context, r) or (reviewable(context, r) and r.status != "draft")
            ]
        )


@router.post("/catalog", response_model=PluginItem, status_code=201)
def create_draft(context: Context, repo: Repository, command: PluginDraft):
    user(context)
    return save_draft(context, repo, command)


@router.patch("/catalog/{item_id}", response_model=PluginItem)
def update_draft(item_id: UUID, context: Context, repo: Repository, command: PluginDraft):
    user(context)
    return save_draft(context, repo, command, item_id)


@router.post("/catalog/{item_id}/check", response_model=PluginItem)
async def check_item(item_id: UUID, context: Context, repo: Repository, command: PluginOperation):
    user(context)
    return await transition(context, repo, item_id, command, "check", endpoint_policy())


@router.post("/catalog/{item_id}/submit", response_model=PluginItem)
async def submit_item(item_id: UUID, context: Context, repo: Repository, command: PluginOperation):
    user(context)
    return await transition(context, repo, item_id, command, "submit", endpoint_policy())


@router.post("/catalog/{item_id}/review", response_model=PluginItem)
async def review_item(item_id: UUID, context: Context, repo: Repository, command: PluginOperation):
    if command.action not in ("approve", "reject", "restore"):
        fail()
    return await transition(context, repo, item_id, command, command.action, endpoint_policy())


@router.post("/catalog/{item_id}/disable", response_model=PluginItem)
async def disable_item(item_id: UUID, context: Context, repo: Repository, command: PluginOperation):
    if context.purpose != "plugin_review":
        raise ModelError("forbidden", 403)
    return await transition(context, repo, item_id, command, "disable", endpoint_policy())
