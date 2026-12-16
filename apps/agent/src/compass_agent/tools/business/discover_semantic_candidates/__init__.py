"""语义候选发现与沉淀业务工具（discover_semantic_candidates）：主动提名保存、显式建草稿或修订已有指标。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, TypeAdapter

from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec

DISCOVER_SEMANTIC_CANDIDATES = "discover_semantic_candidates"


class DiscoverSemanticCandidatesInput(RunContractModel):
    """discover_semantic_candidates 工具输入契约。"""

    source_refs: list[str] | None = Field(
        default=None, description="可选的已授权来源或结果引用 ID 列表"
    )
    owner_scope_id: str | None = Field(
        default=None, max_length=64, description="可选的目标维护归属范围 UUID，默认归属本人个人范围"
    )
    usage_scope_id: str | None = Field(
        default=None, max_length=64, description="可选的目标使用可见范围 UUID"
    )
    result_ref: str | None = Field(
        default=None, max_length=64, description="关联的同会话开放查询或正式查询回执 UUID"
    )
    trigger: Literal["suggest", "requested"] = Field(
        default="suggest",
        description=(
            "触发方式：suggest（本轮开放查询后主动提名，最多 3 项）；"
            "requested（用户明确要求建草稿或修订）"
        ),
    )
    reuse_reason: str | None = Field(
        default=None, max_length=300, description="提名该指标具备团队或周期复用价值的简明理由"
    )
    revise_metric: str | None = Field(
        default=None, max_length=120, description="修订已有指标时填写目标指标名称、代码或资产 UUID"
    )
    fields: dict[str, Any] | None = Field(
        default=None,
        description=(
            "提议保存或修订的指标字段"
            "（name/code/domain/unit/summary/formula/grain/eventTimeField 等）"
        ),
    )


DISCOVER_SEMANTIC_CANDIDATES_ADAPTER = TypeAdapter(DiscoverSemanticCandidatesInput)


def definition(_context: CatalogContext | None = None) -> ToolDefinition:
    """生成提供给模型与 PromptOps 校验的权威工具 Schema。"""
    return ToolDefinition(
        function=ToolFunction(
            name=DISCOVER_SEMANTIC_CANDIDATES,
            description=(
                "基于同会话已授权查询结果提名可复用指标保存建议"
                "（trigger=suggest，单轮最多 3 项，自动排重），"
                "或响应用户明确要求创建指标草稿（trigger=requested）"
                "及修订已有可维护指标（填写 revise_metric 与 fields）。"
                "未获用户卡片确认前不会直接写入或发布目录。"
            ),
            parameters={
                "type": "object",
                **DISCOVER_SEMANTIC_CANDIDATES_ADAPTER.json_schema(by_alias=True),
            },
        )
    )


SPEC = ToolSpec(
    DISCOVER_SEMANTIC_CANDIDATES,
    "business",
    "semantic_propose",
    definition,
    lambda context: context.semantic_propose,
    parallel_safe=False,
)
