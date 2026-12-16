"""语义目录搜索业务工具（search_semantics）：在当前授权语义目录内分页检索实体、术语与指标。"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, TypeAdapter

from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec

SEARCH_SEMANTICS = "search_semantics"


class SearchSemanticsInput(RunContractModel):
    """search_semantics 工具输入契约。"""

    query: str = Field(
        default="", max_length=200, description="搜索关键词（名称、别名、代码或口径说明）"
    )
    kinds: list[Literal["entity", "term", "metric"]] | None = Field(
        default=None,
        description="限定检索资产类型（entity/term/metric），留空检索全部类型",
    )
    domain: str | None = Field(
        default=None,
        max_length=64,
        description="按业务域过滤，如 sales/finance/marketing/inventory",
    )
    scope_filter: Literal["all", "shared", "personal"] | None = Field(
        default=None,
        description="按可见范围过滤：all（全部可见）、shared（共享组织）、personal（个人私有）",
    )
    cursor: str | None = Field(default=None, max_length=64, description="上一页返回的分页游标")
    limit: int = Field(default=12, ge=1, le=50, description="单页返回条数，默认 12，上限 50")


SEARCH_SEMANTICS_ADAPTER = TypeAdapter(SearchSemanticsInput)


def definition(_context: CatalogContext | None = None) -> ToolDefinition:
    """生成提供给模型与 PromptOps 校验的权威工具 Schema。"""
    return ToolDefinition(
        function=ToolFunction(
            name=SEARCH_SEMANTICS,
            description=(
                "在当前工作区已授权的已发布语义目录中搜索实体、术语和指标，"
                "返回匹配原因与续页游标。单次运行最多允许 8 轮不同检索，"
                "分页结果不代表唯一性，正式取数前须调用 resolve_semantics。"
            ),
            parameters={"type": "object", **SEARCH_SEMANTICS_ADAPTER.json_schema(by_alias=True)},
        )
    )


SPEC = ToolSpec(
    SEARCH_SEMANTICS,
    "business",
    "semantic_read",
    definition,
    lambda context: context.semantic_read,
    parallel_safe=True,
)
