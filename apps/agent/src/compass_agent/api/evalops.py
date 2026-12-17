"""Only the authorized Web BFF can request EvalOps snapshots."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from compass_agent import schemas as dto
from compass_agent.api.models import Context, require
from compass_agent.api.sessions import Runtime
from compass_agent.evalops.reader import Sources, read

router = APIRouter(
    prefix="/v1/evalops",
    tags=["evalops"],
    responses={s: {"model": dto.ModelErrorResponse} for s in (401, 403, 404, 409, 422, 503)},
)


async def authorize(context: Context, runtime: Runtime, response: Response):
    response.headers["Cache-Control"] = "no-store"
    require(context, {"evalops"}, "tenant")
    await runtime.access.check(context)
    return Sources(runtime, context)


Access = Annotated[Sources, Depends(authorize)]


@router.get("/runs", response_model=dto.EvalRuns)
async def runs(
    service: Access,
    q: str = Query(default="", max_length=256),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=500),
):
    return await read(service.runs, q.strip(), limit, cursor)


@router.get("/runs/{run_id}", response_model=dto.EvalPreview)
async def preview(run_id: UUID, service: Access, review: bool = True):
    from compass_agent.evalops.review import read_review

    task, result = await read(service.preview, run_id)
    if review and result.source:
        result.review = await read_review(service.runtime, service.context, task, result.source)
        await read(service.revalidate, task)
    return result


@router.post("/availability", response_model=dto.EvalAvailability)
async def availability(data: dto.EvalRunIds, service: Access):
    return await read(service.availability, data.run_ids)
