"""语义解析与消歧业务工具（resolve_semantics）：解析指标称谓与参数并签发 query_ref 或澄清。"""

from __future__ import annotations

from typing import Any

from pydantic import Field, TypeAdapter

from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec

RESOLVE_SEMANTICS = "resolve_semantics"


class ResolveSemanticsInput(RunContractModel):
    """resolve_semantics 工具输入契约。"""

    mention: str = Field(
        min_length=1, max_length=200, description="用户原话或当前语境下的指标称谓/别名/代码"
    )
    metric_id: str | None = Field(
        default=None,
        max_length=64,
        description="已通过上下文或检索唯一确认时的指标资产 UUID；有歧义时须省略",
    )
    dimensions: list[str] | None = Field(
        default=None, max_length=12, description="期望的分组维度名称列表"
    )
    parameters: dict[str, Any] | None = Field(
        default=None,
        description=(
            "查询参数对象（如 start、end、group_by、filters 等，"
            "须使用 YYYY-MM-DD 日期与已定义字段）"
        ),
    )
    historical_as_of: str | None = Field(
        default=None,
        max_length=64,
        description="可选的历史可见截止时刻（须带时区 ISO-8601，且不得晚于本轮有效截止时间）",
    )


RESOLVE_SEMANTICS_ADAPTER = TypeAdapter(ResolveSemanticsInput)


def definition(_context: CatalogContext | None = None) -> ToolDefinition:
    """生成提供给模型与 PromptOps 校验的权威工具 Schema。"""
    return ToolDefinition(
        function=ToolFunction(
            name=RESOLVE_SEMANTICS,
            description=(
                "在完整授权可见目录中解析指标称谓与查询参数。"
                "唯一匹配且具正式绑定时签发本轮加密 query_ref；"
                "存在多个可见同名候选且语境不足以唯一确定时，"
                "将暂停本轮并向用户展示口径选择卡。"
            ),
            parameters={"type": "object", **RESOLVE_SEMANTICS_ADAPTER.json_schema(by_alias=True)},
        )
    )


SPEC = ToolSpec(
    RESOLVE_SEMANTICS,
    "business",
    "semantic_read",
    definition,
    lambda context: context.semantic_read,
    parallel_safe=False,
)
