"""Shipped generic tools; per-Run providers supply authorized bindings."""

from dataclasses import replace

from compass_agent.tools.builtin.create_workflow import SPEC as CREATE_WORKFLOW
from compass_agent.tools.builtin.database_query import SPEC as DATABASE_QUERY
from compass_agent.tools.builtin.final_answer import SPEC as FINAL_ANSWER
from compass_agent.tools.builtin.goal import SPEC as GOAL
from compass_agent.tools.builtin.load_skill import SPEC as LOAD_SKILL
from compass_agent.tools.builtin.memory_forget import SPEC as MEMORY_FORGET
from compass_agent.tools.builtin.memory_get import SPEC as MEMORY_GET
from compass_agent.tools.builtin.memory_save import SPEC as MEMORY_SAVE
from compass_agent.tools.builtin.memory_search import LEGACY_SPEC as LEGACY_MEMORY_SEARCH
from compass_agent.tools.builtin.memory_search import SPEC as MEMORY_SEARCH
from compass_agent.tools.builtin.python_analysis import SPEC as PYTHON_ANALYSIS
from compass_agent.tools.builtin.read_tool_result import SPEC as READ_TOOL_RESULT
from compass_agent.tools.builtin.run_skill_script import SPEC as RUN_SKILL_SCRIPT
from compass_agent.tools.builtin.schedule_read import SPEC as SCHEDULE_READ
from compass_agent.tools.builtin.schedule_write import SPEC as SCHEDULE_WRITE
from compass_agent.tools.builtin.sub_agent import SPEC as SUB_AGENT
from compass_agent.tools.builtin.todo_write import SPEC as TODO_WRITE
from compass_agent.tools.builtin.tool_search import SPEC as TOOL_SEARCH
from compass_agent.tools.business.discover_semantic_candidates import (
    SPEC as DISCOVER_SEMANTIC_CANDIDATES,
)
from compass_agent.tools.business.get_metric_definition import SPEC as GET_METRIC_DEFINITION
from compass_agent.tools.business.query_metric import SPEC as QUERY_METRIC
from compass_agent.tools.business.read_document import SPEC as READ_DOCUMENT
from compass_agent.tools.business.resolve_semantics import SPEC as RESOLVE_SEMANTICS
from compass_agent.tools.business.review_semantic_change import SPEC as REVIEW_SEMANTIC_CHANGE
from compass_agent.tools.business.search_documents import SPEC as SEARCH_DOCUMENTS
from compass_agent.tools.business.search_semantics import SPEC as SEARCH_SEMANTICS
from compass_agent.tools.business.submit_semantic_change import SPEC as SUBMIT_SEMANTIC_CHANGE
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec

TOOLS: tuple[ToolSpec, ...] = (
    FINAL_ANSWER,
    GOAL,
    TODO_WRITE,
    DATABASE_QUERY,
    READ_TOOL_RESULT,
    TOOL_SEARCH,
    LOAD_SKILL,
    RUN_SKILL_SCRIPT,
    PYTHON_ANALYSIS,
    SUB_AGENT,
    CREATE_WORKFLOW,
    SCHEDULE_READ,
    SCHEDULE_WRITE,
    MEMORY_SAVE,
    MEMORY_FORGET,
    MEMORY_SEARCH,
    MEMORY_GET,
    SEARCH_SEMANTICS,
    SEARCH_DOCUMENTS,
    READ_DOCUMENT,
    GET_METRIC_DEFINITION,
    RESOLVE_SEMANTICS,
    QUERY_METRIC,
    DISCOVER_SEMANTIC_CANDIDATES,
    REVIEW_SEMANTIC_CHANGE,
    SUBMIT_SEMANTIC_CHANGE,
)


def effective_spec(spec: ToolSpec, context: CatalogContext) -> ToolSpec:
    """Apply the Run's loading policy without changing catalog or authorization metadata."""
    if context.memory_version == 1 and spec is MEMORY_SEARCH:
        return LEGACY_MEMORY_SEARCH
    if context.memory_version != 2:
        return spec
    if context.memory_read_policy == 1 and (spec is MEMORY_SEARCH or spec is MEMORY_GET):
        policy = replace(spec.governance, channel="always_on", pack="core_base")
    elif context.memory_write_policy == 1 and (spec is MEMORY_SAVE or spec is MEMORY_FORGET):
        policy = replace(
            spec.governance,
            channel="scene_routed",
            pack="deep_analysis_pack",
            requires_explicit_intent=True,
        )
    else:
        return spec
    return replace(spec, governance=policy)


def selected(context: CatalogContext) -> tuple[ToolSpec, ...]:
    return tuple(
        effective_spec(spec, context)
        for spec in TOOLS
        if spec.capability in context.enabled
        and spec.available(context)
        and (spec is not MEMORY_GET or context.memory_version == 2)
    )


def definitions(context: CatalogContext):
    from compass_agent.promptops.structured import enrich_definition

    return [
        enrich_definition(value)
        for spec in selected(context)
        if (value := spec.current_definition(context)) is not None
    ]


def registrations(context: CatalogContext, handler):
    return [spec.register(context, handler) for spec in selected(context)]
