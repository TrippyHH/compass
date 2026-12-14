"""业务启动卡片白名单只读投影端点（GET /v1/prompt-starters）。

信任边界：
- 分析页通过 ``purpose="chat"`` + ``tenant`` 范围读取课程与通用启动卡片；
- 平台模型测试页通过 ``purpose="test"`` + ``platform`` 范围读取模型测试预设；
- 绝不接受客户端传入任意路径、草稿或代次，每次读取均由 PromptReader 固定当前已提交代次。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from compass_agent.api.models import trusted_context
from compass_agent.database import get_engine
from compass_agent.models.errors import ModelError
from compass_agent.promptops.service import PromptOpsService
from compass_agent.schemas import ModelErrorResponse, PromptStarterCards, TrustedContext

router = APIRouter(
    prefix="/v1",
    tags=["prompt-starters"],
    responses={
        401: {"model": ModelErrorResponse},
        403: {"model": ModelErrorResponse},
        503: {"model": ModelErrorResponse},
    },
)


@router.get(
    "/prompt-starters",
    response_model=PromptStarterCards,
    operation_id="prompt_starters",
)
async def get_prompt_starters(
    context: Annotated[TrustedContext, Depends(trusted_context)],
) -> PromptStarterCards:
    if context.purpose == "chat" and context.scope.kind == "tenant":
        purpose = "chat"
    elif context.purpose == "test" and context.scope.kind == "platform":
        purpose = "test"
    else:
        raise ModelError("forbidden", 403)
    svc = PromptOpsService(get_engine())
    data = await run_in_threadpool(svc.starter_cards, purpose=purpose)
    return PromptStarterCards.model_validate(data)
