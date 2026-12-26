"""将个人 L24 的工具回执转换为可复核的、绑定本轮与执行路径的证据。"""

import asyncio
from dataclasses import replace

from compass_agent.context_runtime.source_access import allows, assistant_message
from compass_agent.execution_context import current_execution, execution_path, finish_local_read
from compass_agent.goal.ledger import remember
from compass_agent.runtime.private_state import digest
from compass_agent.tools.contracts import (
    AuthorizedInput,
    ExecutionReceipt,
    ToolExecutionResult,
    json_bytes,
)


def fingerprint(name, args, context):
    if name == "database_query" and args.get("op", "query") == "query" and "sql" in args:
        return "query:" + digest([name, args])
    if name == "query_metric":
        return "query:" + digest([name, args])
    if name == "python_analysis":
        source = context.sources.get(args.get("source_query_id"))
        if source and isinstance(source.data, dict):
            # 跨轮的结果 ID 会改变，写入幂等键绑定原始内容和执行代码。
            data = {
                k: v
                for k, v in source.data.items()
                if k not in {"resultId", "sourceQueryId", "semantic_result_ref", "evidenceIds"}
            }
            return "effect:" + digest([name, args["code"], data])
    return None


def run_refs(journal):
    with journal.store.transaction() as tx:
        msg = assistant_message(tx, journal.run_id)
        return msg.source_refs or [] if msg else []


async def invoke_with_evidence(prepared, context, invoke):
    journal = current_execution.get()
    if not journal or not (
        getattr(journal, "goal_bound", False)
        or ("/subagent:" in execution_path.get() and context.allowed_connections is not None)
    ):
        return await invoke(prepared.args, context)
    name = prepared.tool.name
    key = fingerprint(name, prepared.args, context)
    if not key:
        return await invoke(prepared.args, context)
    cached = await finish_local_read(
        asyncio.to_thread(remember, journal, context, key, None, reuse=True)
    )
    if cached:
        identifier, body = cached
        result = body["result"]
        if (
            name == "database_query"
            and isinstance(result, dict)
            and "resultId" in result
            and "rows" in result
        ):

            async def recheck():
                return await asyncio.to_thread(
                    allows, journal.store, context.trusted, body["sourceRefs"]
                )

            context.sources[result["resultId"]] = AuthorizedInput(
                context.run_id, context.owner, result, recheck
            )
        return ExecutionReceipt(
            context.call_id,
            "ok",
            "confirmed",
            {"reused": True, "result": result, "evidenceIds": [identifier]},
            source_deps=tuple(body["sourceRefs"]),
        )
    receipt = await invoke(prepared.args, context)
    if name == "python_analysis":
        # 必须等 Dispatcher 接收产物，失败的写入不能变成下一轮的命中记录。
        return receipt
    return await persist(journal, context, key, receipt, name)


async def persist(journal, context, key, receipt, name, artifacts=()):
    if receipt.status not in {"ok", "empty"} or not isinstance(receipt.payload, dict):
        return receipt
    if len(json_bytes(receipt.payload)) > 16384:
        return receipt
    refs = list(receipt.source_deps) or await asyncio.to_thread(run_refs, journal)
    refs = [
        {**r, "epoch": str(journal.epoch)} if r["kind"] == "transient" else r
        for r in refs or [{"kind": "transient"}]
    ]
    data = {
        "title": name + " · " + key.split(":")[1][:10],
        "sourceRefs": refs,
        "result": {**receipt.payload, "artifacts": [a.id for a in artifacts]}
        if artifacts
        else receipt.payload,
        "dataVersion": {
            r["connection"]: r["revision"] for r in refs if "revision" in r and "connection" in r
        },
    }
    saved = await finish_local_read(asyncio.to_thread(remember, journal, context, key, data))
    if not saved:
        return receipt
    return replace(receipt, payload={**receipt.payload, "evidenceIds": [saved[0]]})


async def accept_effect(
    prepared, context, receipt, result: ToolExecutionResult
) -> ToolExecutionResult:
    journal = current_execution.get()
    if (
        not getattr(journal, "goal_bound", False)
        or result.status not in {"ok", "empty"}
        or result.artifact_status not in {"none", "ready"}
        or isinstance(result.payload, dict)
        and result.payload.get("reused")
    ):
        return result
    name = prepared.tool.name
    key = fingerprint(name, prepared.args, context)
    if not key:
        return result
    updated = await persist(journal, context, key, receipt, name, result.artifacts)
    return replace(result, payload=updated.payload)
