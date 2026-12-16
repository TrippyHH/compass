"""Supervise the isolated child loop and execute admitted model/tool requests."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import asdict, replace
from uuid import uuid5

from compass_agent.execution_context import current_execution, execution_scope, recorded
from compass_agent.harness.autonomy import AutonomyStopped
from compass_agent.harness.contracts import RunFailure, Step, ToolResult
from compass_agent.harness.subagent_process import FRAME_LIMIT, MAX_STEPS
from compass_agent.models.errors import ModelError
from compass_agent.schemas import ExecutionSubAgent, GenerateInput, ToolCall
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.contracts import (
    PhaseCanceled,
    ResourceUnconfirmed,
    ToolBatchPolicy,
    ToolRejected,
    json_bytes,
)
from compass_agent.tools.dispatcher import CallControl

CHILD_TOOLS = frozenset({"database_query"})


def _tool_observation(result):
    payload = result["payload"]
    if payload is None:
        payload = {"status": result["status"], "code": result["reason_code"]}
    return json_bytes(payload).decode()


class SubAgent:
    def __init__(self, bindings):
        self.bindings = bindings
        self.model_lock = asyncio.Lock()

    async def run(self, prompt, context, *, group=None, identifier=None):
        trace = self.bindings.state.trace
        journal = current_execution.get()
        parent = None
        prepared = None
        owns_node = identifier is None
        key = f"subagent:{context.step_id}:{context.call_id}"
        if journal:
            prepared = await journal.subagent_begin(key, prompt, context.step_id)
            parent = journal.parent.set(prepared[0])
        try:
            with execution_scope(key):
                if trace and identifier is None:
                    identifier = trace.start(
                        "subagent",
                        "子 Agent",
                        subagent=ExecutionSubAgent(name="子 Agent"),
                        **({"parentId": group} if group else {}),
                    )
                result = await self._process(prompt, context, identifier)
                if journal:
                    await journal.host_result(prepared, result, notify=False)
                if trace and identifier and owns_node:
                    trace.finish(identifier, "completed")
                return result
        except BaseException as error:
            if trace and identifier and owns_node:
                trace.finish(
                    identifier,
                    "canceled" if isinstance(error, asyncio.CancelledError) else "failed",
                )
            raise
        finally:
            if journal and parent is not None:
                journal.parent.reset(parent)

    async def _process(self, prompt, context, node_id):
        bindings = self.bindings
        runtime = bindings.runtime
        assert runtime is not None
        trace = bindings.state.trace
        names = CHILD_TOOLS.intersection(context.visible_names)
        declarations = runtime.registry.definitions(names)
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            "compass_agent.harness.subagent_process",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=FRAME_LIMIT,
            # Importing asyncio on Windows needs SystemRoot for Winsock.
            env={"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {},
        )
        reader, writer = process.stdout, process.stdin
        assert reader is not None and writer is not None
        steps = {}

        async def send(value):
            line = json_bytes(value)
            if len(line) >= FRAME_LIMIT:
                raise ToolRejected("subagent_protocol_error")
            writer.write(line + b"\n")
            await writer.drain()

        try:
            # 受管模式下由父进程按 Run 固定代次渲染子 Agent 系统提示词，通过有界启动帧下发
            system_text: str | None = None
            journal = current_execution.get()
            if (
                journal is not None
                and getattr(journal, "context_runtime", None) is not None
                and getattr(journal, "prompt_reader", None) is not None
            ):
                from sqlalchemy.orm import Session

                from compass_agent.promptops.catalog import VARIABLES
                from compass_agent.promptops.errors import IncompatibleGeneration
                from compass_agent.promptops.template import render_template
                from compass_agent.schemas import RUN_STREAM_LIMITS

                gen = int(journal.context_runtime["generation"])
                try:
                    with Session(journal.store.engine) as tx:
                        loaded = journal.prompt_reader.load_logical(
                            tx,
                            gen,
                            ("support/subagent/analysis.md", "shared/tools/database-query.md"),
                        )
                    sub_text = render_template(
                        loaded["support/subagent/analysis.md"].text,
                        {"tool_limit": str(RUN_STREAM_LIMITS["toolsPerStep"])},
                        {"tool_limit": VARIABLES["tool_limit"]},
                        path="support/subagent/analysis.md",
                    )
                    db_text = loaded["shared/tools/database-query.md"].text
                    system_text = f"{sub_text.strip()}\n\n{db_text.strip()}"
                except IncompatibleGeneration:
                    # 仅对历史旧代次缺路径降级，摘要损坏（IncompleteGeneration）严格 Fail-Closed
                    system_text = None

            # Child attempts share the parent budget. Serialize model calls across children.
            startup_frame = {
                "prompt": prompt,
                "tools": [item.model_dump(mode="json") for item in declarations],
                "controlled": bindings.controlled is not None,
            }
            if system_text:
                startup_frame["system_text"] = system_text
            await send(startup_frame)
            while True:
                context.require_running()
                line = await reader.readline()
                if not line or len(line) > FRAME_LIMIT:
                    raise ToolRejected("subagent_protocol_error")
                frame = json.loads(line)
                kind = frame["type"]
                if kind == "done" and steps:
                    return {"answer": bindings.executor._final_answer(frame["answer"])}
                if kind == "error":
                    raise ToolRejected("subagent_incomplete")
                index = frame["index"]
                if type(index) is not int or not 1 <= index <= MAX_STEPS:
                    raise ToolRejected("subagent_protocol_error")
                if kind == "model" and index == len(steps) + 1:
                    request = GenerateInput.model_validate(frame["request"])
                    if request.tools != declarations or request.stream or request.thinking:
                        raise ToolRejected("subagent_protocol_error")
                    step, model_node, response = await self._model(index, request, context, node_id)
                    steps[index] = (step, model_node, response.tool_calls)
                    await send(response.model_dump(mode="json"))
                elif kind == "tools" and index == len(steps) and index in steps:
                    step, model_node, calls = steps[index]
                    if not calls or tuple(
                        ToolCall.model_validate(item) for item in frame["calls"]
                    ) != tuple(calls):
                        raise ToolRejected("subagent_protocol_error")
                    steps[index] = (step, model_node, ())
                    await send(await self._tools(step, model_node, tuple(calls), context, names))
                    if trace and model_node:
                        trace.finish(model_node)
                else:
                    raise ToolRejected("subagent_protocol_error")
        except RunFailure as error:
            raise ToolRejected(error.code) from None
        except ModelError as error:
            raise ToolRejected(bindings.executor._model_error(error.code)) from None
        except (ValueError, OSError, KeyError, TypeError):
            raise ToolRejected("subagent_protocol_error") from None
        except asyncio.CancelledError as error:
            raise PhaseCanceled(
                cleanup_confirmed=context.control.cleanup_confirmed
                and (not isinstance(error, PhaseCanceled) or error.cleanup_confirmed)
            ) from None
        finally:
            writer.close()
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.wait()

    async def _model(self, index, request, context, node_id):
        bindings = self.bindings
        trace = bindings.state.trace
        identifier = uuid5(context.step_id, f"{context.call_id}:model:{index}")
        step = Step(identifier, index, uuid5(identifier, "attempt"))
        node = (
            trace.start(
                "model",
                "分析子任务",
                parentId=node_id,
                stepId=str(step.id),
                modelCallId=str(step.model_call_id),
            )
            if trace
            else None
        )
        async with self.model_lock:
            budget = bindings.budget if bindings.controlled else None
            if budget:
                budget.require_step()
                budget.generation = step.model_call_id
            # The child owns its invocation deadline without replacing the parent Run phase.
            now = asyncio.get_running_loop().time()
            model_control = CallControl(context.control, min(context.control.deadline_at, now + 25))
            try:
                async with asyncio.timeout_at(model_control.deadline_at):
                    response = await bindings.executor._invoke_model(
                        step,
                        request,
                        bindings.route,
                        context.trusted,
                        model_control,
                        budget,
                        publish_text=False,
                    )
            except TimeoutError:
                raise ToolRejected("subagent_model_timeout") from None
            if budget:
                budget.require_continue()
                if response.error_code == "model_timeout":
                    raise AutonomyStopped("execution_timeout")
            bindings.executor._require_complete(response)
        if trace and node:
            trace.model_content(str(step.id), response, node_id=node)
            if not response.tool_calls:
                trace.finish(node)
        return step, node, response

    async def _tools(self, step, node, calls, context, names):
        runtime = self.bindings.runtime
        trace = self.bindings.state.trace
        assert runtime is not None
        if trace and node:
            trace.steps[str(step.id)] = node
            trace.bind_calls(str(step.id), calls, ())

        def started(prepared):
            if trace:
                trace.begin_call(str(step.id), prepared.call_id)

        def event(value):
            if trace and (identifier := trace.calls.get((str(step.id), value.tool_call_id))):
                trace.finish(
                    identifier,
                    "completed" if value.status in {"ok", "empty"} else "failed",
                    detail=trace.tool_detail(identifier, output_json=value.output_json),
                )

        child_context = replace(
            context,
            step_id=step.id,
            visible_names=names,
            caller="model",
            emit=event,
            on_start=started,
            sources={},
        )

        async def dispatch():
            results = []
            for item in await dispatch_batch(
                runtime.dispatcher, calls, child_context, ToolBatchPolicy()
            ):
                receipt = asdict(item)
                # The model fingerprints the exact tool message, including JSON key order.
                receipt["observation_json"] = _tool_observation(receipt)
                # 随子 Agent 工具回执带回真实只读快照来源凭据，供重放与父 Run 撤权归因
                payload_obj = receipt.get("payload")
                res_id = payload_obj.get("resultId") if isinstance(payload_obj, dict) else None
                if isinstance(res_id, str) and res_id in child_context.sources:
                    src_ref = child_context.sources[res_id].access_ref
                    if src_ref is not None:
                        receipt["access_ref"] = src_ref
                results.append(receipt)
            return results

        results = await recorded(
            "tool",
            f"child-tools:{step.index}",
            {"calls": [call.model_dump(mode="json") for call in calls]},
            dispatch,
            list[dict],
        )
        # 将子 Agent 采纳的事实 ID 与细粒度数据来源凭据汇入父 Run Journal，堵住子任务撤权绕过
        parent_journal = current_execution.get()
        if parent_journal is not None and getattr(parent_journal, "context_runtime", None):
            call_names = {c.id: c.function.name for c in calls}
            for item in results:
                if item.get("status") not in {"ok", "empty"}:
                    continue
                cid = str(item.get("call_id") or "")
                if cid:
                    parent_journal.accepted_fact_refs.add(f"call:{cid}")
                payload_obj = item.get("payload")
                if isinstance(payload_obj, dict) and isinstance(payload_obj.get("resultId"), str):
                    parent_journal.accepted_fact_refs.add(payload_obj["resultId"])
                src_ref = item.get("access_ref")
                if isinstance(src_ref, dict):
                    if src_ref not in parent_journal.accepted_source_refs:
                        parent_journal.accepted_source_refs.append(src_ref)
                elif (
                    call_names.get(cid) == "database_query"
                    and isinstance(payload_obj, dict)
                    and "resultId" in payload_obj
                    and context.trusted.scope.kind == "tenant"
                ):
                    fallback_ref = {
                        "tenantId": str(context.trusted.scope.tenant_id),
                        "workspaceId": str(context.trusted.scope.workspace_id),
                        "binding": str(context.trusted.scope.workspace_id),
                        "revision": "1",
                        "kind": "ephemeral",
                    }
                    if fallback_ref not in parent_journal.accepted_source_refs:
                        parent_journal.accepted_source_refs.append(fallback_ref)
        for item in results:
            if item["cleanup"] == "unconfirmed":
                raise ResourceUnconfirmed()
            if item["status"] in {"canceled", "timeout"}:
                raise PhaseCanceled(cleanup_confirmed=True)
        return [
            asdict(
                ToolResult(
                    item["call_id"],
                    "ok" if item["status"] in {"ok", "empty"} else "error",
                    item["observation_json"]
                    if "observation_json" in item
                    else _tool_observation(item),
                )
            )
            for item in results
        ]
