"""模型只能提交布局意图与结果句柄，查询、权限和脚本签名由运行时提供。"""

import asyncio
from dataclasses import replace
from typing import Literal

from pydantic import Field, ValidationError

from compass_agent.dashboards.evolution import SKILL
from compass_agent.execution_context import current_execution
from compass_agent.schemas import DashboardSpec, StrictModel, ToolDefinition, ToolFunction
from compass_agent.tools.contracts import InProcessBinding, RegisteredTool, ToolPolicy, ToolRejected
from compass_agent.tools.registry import bounded_payload, parse_arguments

BUILD = "build_dashboard_bundle.py"
VALIDATE = "validate_dashboard_and_report.py"


class ScriptArgs(StrictModel):
    skill_name: str
    script_name: Literal["build_dashboard_bundle.py", "validate_dashboard_and_report.py"]
    source_query_ids: list[str] = Field(min_length=1, max_length=8)
    params_json: str = Field(max_length=16000)


def parse(raw):
    try:
        args = ScriptArgs.model_validate(parse_arguments(raw))
        intent = parse_arguments(args.params_json)
        if (
            args.skill_name.removeprefix("builtin:") != SKILL
            or not isinstance(intent, dict)
            or not intent.get("cards")
        ):
            raise ValueError
        return args.model_dump()
    except (ValidationError, ValueError):
        raise ToolRejected("invalid_parameters") from None


async def resolve_inputs(ctx, session, journal, ids):
    datasets, bindings, plans = {}, {}, {}
    for key in ids:
        source = ctx.sources.get(key) or session.table_sources.get(key)
        if (
            not source
            or source.owner != ctx.owner
            or source.run_id != ctx.run_id
            or not source.query
            or source.query.get("op") != "query"
            or not source.reference
            or source.reference.get("kind") == "transient"
        ):
            raise ToolRejected("sandbox_source_denied")
        if source.revalidate and not await ctx.control.perform(source.revalidate):
            raise ToolRejected("sandbox_source_stale")
        data = source.data
        if data.get("truncated"):
            raise ToolRejected("result_limit")
        if key in session.table_sources:
            datasets[key] = await asyncio.to_thread(journal.results.table_rows, ctx, key, 2097152)
        else:
            datasets[key] = [dict(zip(data["columns"], row, strict=True)) for row in data["rows"]]
        bindings[key] = dict(resultId=key, sourceQueryId=key, reference=source.reference)
        plans[key] = source.query
    return datasets, bindings, plans


def registration(session, sandbox):
    async def invoke(args, context):
        from compass_agent.dashboards.assets import invalidate_draft, save_draft

        if "builtin:" + SKILL not in session.active or session.failures >= 3:
            raise ToolRejected("skill_not_available")
        journal = current_execution.get()
        if session.receipt:
            await asyncio.to_thread(
                invalidate_draft, journal.store, context.trusted, context.run_id
            )
            session.receipt = None
        datasets, bindings, plans = await resolve_inputs(
            context, session, journal, args["source_query_ids"]
        )
        data = dict(
            intent=parse_arguments(args["params_json"]),
            datasets=datasets,
            bindings=bindings,
            learned=session.learned["rules"],
        )
        receipt = await sandbox.execute_skill(context, args["script_name"], data, session)
        if receipt.status != "ok":
            return receipt
        result = receipt.payload
        payload = {}
        try:
            if args["script_name"] == BUILD:
                DashboardSpec.model_validate(result["spec"])
                payload = dict(
                    values=result["values"],
                    report=result["report"][:1024],
                    next="validate_dashboard_and_report.py",
                )
            elif result["valid"]:
                context.require_running()
                bundle = result["bundle"]
                DashboardSpec.model_validate(bundle["spec"])
                identifier = await asyncio.to_thread(
                    save_draft,
                    journal.store,
                    context,
                    bundle,
                    plans,
                    result["validation_receipt"],
                    session,
                )
                payload = dict(
                    draft_id=str(identifier),
                    validation_receipt=result["validation_receipt"],
                    values=bundle["values"],
                )
            else:
                payload = dict(errors=result["errors"][:6], remaining=2 - session.failures)
        except (KeyError, ValueError, TypeError):
            raise ToolRejected("invalid_parameters") from None
        return replace(
            receipt, payload=payload, source_deps=tuple(b["reference"] for b in bindings.values())
        )

    params = ScriptArgs.model_json_schema()
    definition = ToolDefinition(
        function=ToolFunction(
            name="run_skill_script",
            description="只读运行已激活技能脚本。传授权结果 ID 和布局 JSON，禁止传原始行。",
            parameters=params,
        )
    )
    return RegisteredTool(
        "run_skill_script",
        definition,
        ToolPolicy(),
        InProcessBinding(invoke),
        parse,
        lambda args, ctx: None,
        bounded_payload,
    )
