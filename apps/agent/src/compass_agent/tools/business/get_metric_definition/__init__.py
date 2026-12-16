"""语义资产详情业务工具（get_metric_definition）：读取固定清单中可见资产的完整定义、别名与关系。"""

from __future__ import annotations

from pydantic import Field, TypeAdapter

from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec

GET_METRIC_DEFINITION = "get_metric_definition"


class GetMetricDefinitionInput(RunContractModel):
    """get_metric_definition 工具输入契约。"""

    asset_id: str = Field(
        min_length=1, max_length=64, description="目标语义资产 UUID（实体、术语或指标均可）"
    )
    version_id: str | None = Field(
        default=None,
        max_length=64,
        description="可选的特定版本 UUID，省略则读取固定清单中的生效版本",
    )


GET_METRIC_DEFINITION_ADAPTER = TypeAdapter(GetMetricDefinitionInput)


def definition(_context: CatalogContext | None = None) -> ToolDefinition:
    """生成提供给模型与 PromptOps 校验的权威工具 Schema。"""
    return ToolDefinition(
        function=ToolFunction(
            name=GET_METRIC_DEFINITION,
            description=(
                "读取当前运行固定清单中指定可见资产（实体、术语或指标）的完整口径定义、公式、单位、粒度、别名与可见关联关系。"
                "仅释义查询无需访问业务明细库。"
            ),
            parameters={
                "type": "object",
                **GET_METRIC_DEFINITION_ADAPTER.json_schema(by_alias=True),
            },
        )
    )


SPEC = ToolSpec(
    GET_METRIC_DEFINITION,
    "business",
    "semantic_read",
    definition,
    lambda context: context.semantic_read,
    parallel_safe=True,
)
