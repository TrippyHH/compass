"""Retrieve memories within the current Run's trusted scope."""

from typing import get_args

from pydantic import Field

from compass_agent.memory.client import MemoryType
from compass_agent.memory.tool import Arguments, memory_tool
from compass_agent.tools.catalog_contracts import ToolSpec


class LegacySearch(Arguments):
    query: str = Field(
        min_length=1,
        max_length=200,
        description="要翻查的历史事项、业务实体或问题关键词，至多 200 字。",
    )
    memory_type: str | None = Field(
        None,
        json_schema_extra={"enum": [*get_args(MemoryType), ""]},
        description="限定记忆类型，省略或传空字符串搜索所有类型。",
    )
    limit: int = Field(5, ge=1, le=10, description="最多返回的记忆条数（1–10），默认 5。")


async def legacy_search(client, args, _execution):
    result = await client.search(**args)
    return {
        "items": [
            {k: item[k] for k in ("id", "memory_type", "content", "valid_to")}
            for item in result["items"]
        ],
        "match_stage": result["match_stage"],
    }


LEGACY_SPEC: ToolSpec = memory_tool("memory_search", LegacySearch, legacy_search, writes=False)


class Search(Arguments):
    query: str = Field(
        min_length=1,
        max_length=200,
        description=(
            "要核查的一项约定、历史事项或业务实体，至多 200 字。"
            "补查时只描述缺少的条件，保留区分对象或时间所需的限定。"
        ),
    )
    memory_types: list[MemoryType] | None = Field(
        None, max_length=6, description="可选，限定一种或多种记忆类型，省略时查询所有类型。"
    )
    as_of: str | None = Field(
        None, description="核查历史时填写当时的业务日期 YYYY-MM-DD，省略时取当前时间。"
    )
    limit: int = Field(5, ge=1, le=10, description="最多返回的记忆条数（1–10），默认 5。")


async def search(client, args, execution):
    from compass_agent.memory.client import SearchDiagnostics, timed_hybrid_search
    from compass_agent.memory.recall import history_instant, render_search

    date = args.get("as_of")
    instant = history_instant(date)

    diagnostics = SearchDiagnostics()
    response, embedding_ms, search_ms, tool_ms = await timed_hybrid_search(
        client,
        query=args["query"],
        memory_types=args.get("memory_types"),
        as_of=instant,
        limit=args.get("limit", 5),
        budget=client.search_timeout_seconds,
        remaining=execution.control.remaining,
        check=execution.require_running,
        diagnostics=diagnostics,
    )
    if client.trace_sink is not None:
        client.trace_sink.submit_memory_search(
            execution,
            response["trace"],
            degraded_reason=response["degraded_reason"],
            embedding_ms=embedding_ms,
            search_ms=search_ms,
            tool_ms=tool_ms,
            diagnostics=diagnostics,
        )
    return {"memory_xml": render_search(response["items"], date, bool(response["degraded_reason"]))}


SPEC: ToolSpec = memory_tool("memory_search", Search, search, writes=False)
