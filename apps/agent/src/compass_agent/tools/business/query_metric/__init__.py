"""正式指标受控执行业务工具（query_metric）：按 query_ref 执行查询、双期对比或父级下钻。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, TypeAdapter

from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec

QUERY_METRIC = "query_metric"


class QueryMetricInput(RunContractModel):
    """query_metric 工具输入契约。"""

    query_ref: str = Field(
        min_length=1, max_length=64, description="本轮 resolve_semantics 签发的加密 query_ref UUID"
    )
    operation: Literal["query", "compare", "drilldown"] = Field(
        default="query",
        description="执行模式：query（单期查询）、compare（与对照期比较）、drilldown（在父级分组约束下细分下钻）",
    )
    parameters: dict[str, Any] | None = Field(
        default=None,
        description=(
            "drilldown 模式下用于指定子分组（如 group_by）的参数对象；"
            "变更本期或过滤须重新 resolve_semantics"
        ),
    )
    comparison: dict[str, Any] | None = Field(
        default=None,
        description=(
            "compare 模式必填的对照期窗口对象（包含 start 与 end，可直接采用 previousEqualWindow）"
        ),
    )
    parent_group: dict[str, Any] | None = Field(
        default=None,
        description="drilldown 模式可选的父级筛选条件键值对（从 total 开始时可省略）",
    )


QUERY_METRIC_ADAPTER = TypeAdapter(QueryMetricInput)


def definition(_context: CatalogContext | None = None) -> ToolDefinition:
    """生成提供给模型与 PromptOps 校验的权威工具 Schema。"""
    return ToolDefinition(
        function=ToolFunction(
            name=QUERY_METRIC,
            description=(
                "使用本轮 resolve_semantics 签发的 query_ref 在受限只读连接上执行已核准指标绑定，"
                "支持单期查询（query）、同截止双期对比（compare）与父级约束下钻（drilldown），"
                "返回带 resultId、版本、口径、单位与可加性的正式回执。"
            ),
            parameters={"type": "object", **QUERY_METRIC_ADAPTER.json_schema(by_alias=True)},
        )
    )


SPEC = ToolSpec(
    QUERY_METRIC,
    "business",
    "semantic_query",
    definition,
    lambda context: context.semantic_query,
    parallel_safe=True,
)
