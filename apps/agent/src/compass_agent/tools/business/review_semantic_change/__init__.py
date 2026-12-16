"""语义变更审查业务工具（review_semantic_change）：检查草稿校验项、同名冲突与反向依赖影响范围。"""

from __future__ import annotations

from pydantic import Field, TypeAdapter

from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec

REVIEW_SEMANTIC_CHANGE = "review_semantic_change"


class ReviewSemanticChangeInput(RunContractModel):
    """review_semantic_change 工具输入契约。"""

    version_id: str = Field(
        min_length=1, max_length=64, description="待审查的语义资产草稿版本 UUID"
    )


REVIEW_SEMANTIC_CHANGE_ADAPTER = TypeAdapter(ReviewSemanticChangeInput)


def definition(_context: CatalogContext | None = None) -> ToolDefinition:
    """生成提供给模型与 PromptOps 校验的权威工具 Schema。"""
    return ToolDefinition(
        function=ToolFunction(
            name=REVIEW_SEMANTIC_CHANGE,
            description=(
                "审查指定语义资产草稿版本，返回口径摘要、阻断性校验发现、同名冲突告警与下游引用影响清单，"
                "供获授权维护者在送审前评估变更风险。"
            ),
            parameters={
                "type": "object",
                **REVIEW_SEMANTIC_CHANGE_ADAPTER.json_schema(by_alias=True),
            },
        )
    )


SPEC = ToolSpec(
    REVIEW_SEMANTIC_CHANGE,
    "business",
    "semantic_govern",
    definition,
    lambda context: context.semantic_govern,
    parallel_safe=True,
)
