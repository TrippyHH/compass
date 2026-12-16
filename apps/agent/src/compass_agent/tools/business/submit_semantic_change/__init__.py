"""语义变更送审业务工具（submit_semantic_change）：将已审查无阻断项的草稿提交进入双人审批流程。"""

from __future__ import annotations

from pydantic import Field, TypeAdapter

from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec

SUBMIT_SEMANTIC_CHANGE = "submit_semantic_change"


class SubmitSemanticChangeInput(RunContractModel):
    """submit_semantic_change 工具输入契约。"""

    version_id: str = Field(
        min_length=1, max_length=64, description="待送审的语义资产草稿版本 UUID"
    )
    expected_digest: str = Field(
        min_length=1,
        max_length=128,
        description="review_semantic_change 返回的草稿内容摘要，用于防并发漂移",
    )
    note: str = Field(min_length=1, max_length=500, description="本次送审的业务变更说明")
    request_key: str = Field(min_length=1, max_length=128, description="本次送审动作的幂等请求键")
    binding_id: str | None = Field(
        default=None, max_length=64, description="可选关联的本地可执行绑定 UUID"
    )


SUBMIT_SEMANTIC_CHANGE_ADAPTER = TypeAdapter(SubmitSemanticChangeInput)


def definition(_context: CatalogContext | None = None) -> ToolDefinition:
    """生成提供给模型与 PromptOps 校验的权威工具 Schema。"""
    return ToolDefinition(
        function=ToolFunction(
            name=SUBMIT_SEMANTIC_CHANGE,
            description=(
                "仅在获授权语义维护者明确要求送审且前置审查无阻断项时调用，校验草稿摘要后提交进入业务与数据两级人工审批。"
                "不直接发布或跳过双人审批。"
            ),
            parameters={
                "type": "object",
                **SUBMIT_SEMANTIC_CHANGE_ADAPTER.json_schema(by_alias=True),
            },
        )
    )


SPEC = ToolSpec(
    SUBMIT_SEMANTIC_CHANGE,
    "business",
    "semantic_govern",
    definition,
    lambda context: context.semantic_govern,
    parallel_safe=False,
)
