"""目标与子任务只从当前会话所有者的授权投影读取。"""

import asyncio
from uuid import UUID

from fastapi import APIRouter, Response

from compass_agent.api.runs import RunContext
from compass_agent.api.sessions import Runtime
from compass_agent.context_runtime.source_access import project_sources
from compass_agent.goal.controller import act
from compass_agent.goal.service import view
from compass_agent.models.errors import ModelError
from compass_agent.runtime.journal import ExecutionJournal
from compass_agent.runtime.public_visibility import visible_response
from compass_agent.schemas import ChildTrace, GoalAction, GoalResponse

router = APIRouter(prefix="/v1/analysis", tags=["sessions"])


@router.get("/sessions/{session_id}/goal", response_model=GoalResponse)
async def goal(session_id: UUID, service: Runtime, context: RunContext, response: Response):
    response.headers["Cache-Control"] = "no-store"
    await service.access.check(context)
    return await asyncio.to_thread(view, service.store, session_id, context)


@router.post("/sessions/{session_id}/goal/actions", response_model=GoalResponse)
async def action(
    session_id: UUID, command: GoalAction, service: Runtime, context: RunContext, response: Response
):
    response.headers["Cache-Control"] = "no-store"
    await service.access.check(context)
    if command.action == "resume":
        before = await asyncio.to_thread(view, service.store, session_id, context)
        if before["runId"]:
            run = await asyncio.to_thread(service.store.read_run, UUID(before["runId"]), context)
            if run.status == "paused":
                journal = ExecutionJournal(
                    service.store, service.publisher, run.id, run.execution_epoch
                )
                await asyncio.to_thread(journal.validate_checkpoint)
                await service.streams.validate(run)
    result = await asyncio.to_thread(act, service.store, context, session_id, command)
    if result["control"] == "cancel":
        control = service.controls.get(UUID(result["runId"]))
        if control:
            control.request_stop("user")
    return await asyncio.to_thread(view, service.store, session_id, context)


def subtree(snapshot, rid, cid):
    nodes = {}
    for p in snapshot.packets:
        if (
            p.run_id == rid
            and p.event.type == "view.upsert"
            and p.event.payload.kind == "execution.node"
        ):
            node = p.event.payload.value
            if node.id not in nodes or nodes[node.id].revision < node.revision:
                nodes[node.id] = node
    roots = [
        n.id
        for n in nodes.values()
        if n.kind == "subagent" and n.subagent and n.subagent.child_run_id == cid
    ]
    cursor = next((c for c in snapshot.cursors if c.run_id == rid), None)
    if len(roots) != 1 or not cursor:
        raise ModelError("not_found", 404)
    # 沿可信的 parentId 取闭包，拒绝把父级和兄弟任务的详情带进响应。
    included = set(roots)
    while children := {n.id for n in nodes.values() if n.parent_id in included} - included:
        included.update(children)
    return ChildTrace(
        runId=rid,
        childRunId=cid,
        seq=cursor.seq,
        nodes=sorted(
            [n for n in nodes.values() if n.id in included], key=lambda n: n.started_at_ms
        ),
    )


@router.get("/runs/{run_id}/children/{child_id}", response_model=ChildTrace)
async def child(
    run_id: UUID, child_id: UUID, service: Runtime, context: RunContext, response: Response
):
    response.headers["Cache-Control"] = "no-store"
    await service.access.check(context)
    visibility = await service.access.visibility(context)
    if not visibility["details"]:
        raise ModelError("not_found", 404)
    run = await asyncio.to_thread(service.store.read_run, run_id, context)
    snapshot = await asyncio.to_thread(
        service.reader.messages, run.session_id, context, cursor=None, run_id=run_id
    )
    projected = await asyncio.to_thread(project_sources, service.store, snapshot, context)
    return subtree(visible_response(projected, details=True), str(run_id), str(child_id))
