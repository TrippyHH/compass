"""Supervise the isolated child loop and execute admitted model/tool requests."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import asdict, replace
from uuid import uuid5

from compass_agent.execution_context import current_execution, execution_scope, recorded
from compass_agent.goal import handoff
from compass_agent.goal.contracts import REPORT, Progress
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

CHILD_TOOLS = frozenset(
    {
        "database_query",
        "read_tool_result",
        "search_semantics",
        "get_metric_definition",
        "query_metric",
        "search_documents",
        "read_document",
        "schedule_read",
    }
)


def _tool_observation(result):
    payload = result["payload"]
    if payload is None:
        payload = {"status": result["status"], "code": result["reason_code"]}
    return json_bytes(payload).decode()


class SubAgent:
    def __init__(self, bindings):
        self.bindings = bindings
        self.slots = asyncio.Semaphore(2)

    async def delegate(self, tasks, context, group):
        parent = self.bindings.budget
        if not parent.can_slice([t.max_steps for t in tasks[:2]]):
            raise ToolRejected("delegation_budget_exceeded")
        journal = current_execution.get()
        if journal:
            entry = self.bindings.runtime.registry.entries.get("database_query")
            context = replace(
                context, allowed_connections=entry.connection_ids if entry else frozenset()
            )
        packages = await asyncio.to_thread(handoff.packages, journal, context, tasks)

        async def one(i, task):
            data, connections = packages[i]
            # 省略工具时沿用父任务的只读范围，显式空数组表示仅处理交接材料。
            names = (
                frozenset(task.tools)
                if "tools" in task.model_fields_set
                else CHILD_TOOLS.intersection(context.visible_names)
            )
            scoped = replace(context, visible_names=names, allowed_connections=connections)
            async with self.slots:
                return await self.run(
                    json.dumps(data, ensure_ascii=False, sort_keys=True),
                    scoped,
                    group=group,
                    index=i,
                    task=task,
                )

        # 返回顺序与委派顺序一致，取消父任务时等待所有子进程退出。
        children = [asyncio.create_task(one(i, t)) for i, t in enumerate(tasks)]
        try:
            return {"deliveries": await asyncio.gather(*children)}
        finally:
            for future in children:
                if not future.done():
                    future.cancel()
            await asyncio.gather(*children, return_exceptions=True)

    async def run(self, prompt, context, *, group=None, identifier=None, index=None, task=None):
        trace = self.bindings.state.trace
        journal = current_execution.get()
        key = f"subagent:{context.step_id}:{context.call_id}"
        if index is not None:
            key += f":{index}"
        prepared = await journal.subagent_begin(key, prompt, context.step_id) if journal else None
        cid = prepared[0] if prepared else uuid5(context.step_id, key)
        child = handoff.ChildSession(
            str(cid),
            task.name if task else "子 Agent",
            task.max_steps if task else 3,
            structured=task is not None,
        )
        descriptor = ExecutionSubAgent(
            name=child.name, taskName=child.name, childRunId=child.child_id
        )
        if trace:
            if identifier is None:
                identifier = trace.start(
                    "subagent",
                    child.name,
                    subagent=descriptor,
                    **({"parentId": group} if group else {}),
                )
            else:
                trace.update(identifier, subagent=descriptor)
        parent = journal.parent.set(cid) if journal else None
        try:
            with execution_scope(key):
                if prepared and prepared[2] is not None:
                    value = prepared[2]["result"]
                else:
                    reason = "natural_end"
                    answer = ""
                    try:
                        with self.bindings.budget.child_budget(steps=child.max_steps) as budget:
                            answer = await self._process(
                                prompt,
                                replace(context, budget=budget, call_id=str(cid)),
                                identifier,
                                child,
                            )
                        if child.returned:
                            reason = "returned"
                    except AutonomyStopped:
                        reason = "budget"
                    except ToolRejected as exc:
                        reason = "step_limit" if exc.code == "step_limit" else "error"
                    if not child.structured and reason != "natural_end":
                        raise ToolRejected("subagent_incomplete")
                    value = handoff.delivery(child, answer, reason)
                    if journal:
                        await journal.host_result(prepared, value, notify=False)
                await asyncio.to_thread(handoff.merge, journal, context, child, value)
                if trace and identifier:
                    trace.finish(
                        identifier,
                        "failed" if value["status"] == "failed" else "completed",
                        # 轨迹只展示可见结论或固定失败文案，不把底层异常正文发到页面。
                        summary=(
                            value["answer"]
                            or {
                                "budget": "子任务预算已用尽",
                                "step_limit": "子任务已达步数上限",
                                "error": "子任务执行失败，未能交回结果",
                            }.get(value["reason"], "子任务未交回结论")
                        )[:512],
                        subagent=descriptor.model_copy(update={"delivery_status": value["status"]}),
                    )
                # 保持旧工作流按 answer 反序列化时的响应形状。
                if not child.structured:
                    if value["status"] == "failed":
                        raise ToolRejected("subagent_incomplete")
                    return {"answer": value["answer"]}
                return value
        except BaseException as error:
            if trace and identifier:
                trace.finish(
                    identifier,
                    "canceled" if isinstance(error, asyncio.CancelledError) else "failed",
                )
            raise
        finally:
            if journal and parent is not None:
                journal.parent.reset(parent)

    async def _process(self, prompt, context, node_id, child):
        from compass_agent.prompt_assets import prompt_text
        from compass_agent.schemas import RUN_STREAM_LIMITS

        bindings = self.bindings
        runtime = bindings.runtime
        assert runtime is not None
        trace = bindings.state.trace
        names = CHILD_TOOLS.intersection(context.visible_names)
        declarations = runtime.registry.definitions(names)
        if child.structured:
            declarations.append(handoff.report_tool())
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            # 隔离模式会忽略 PYTHONUTF8，显式按 UTF-8 读取中文提示词资产。
            "-X",
            "utf8",
            "-m",
            "compass_agent.harness.subagent_process",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=FRAME_LIMIT,
            # Windows 子进程初始化系统库依赖 SystemRoot，仍隔离宿主的其余变量。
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
            # 每个子进程独占预算切片，宿主仍逐次验证工具调用。
            await send(
                {
                    "prompt": prompt,
                    "maxSteps": child.max_steps,
                    "system": "\n".join(
                        (
                            prompt_text("support/subagent/analysis.md"),
                            prompt_text("shared/fragments/tool-limit.md").replace(
                                "{{tool_limit}}", str(RUN_STREAM_LIMITS["toolsPerStep"])
                            ),
                            prompt_text("shared/tools/database-query.md"),
                        )
                    ),
                    "tools": [item.model_dump(mode="json") for item in declarations],
                    "controlled": bindings.controlled is not None,
                }
            )
            while True:
                context.require_running()
                line = await reader.readline()
                if not line or len(line) > FRAME_LIMIT:
                    raise ToolRejected("subagent_protocol_error")
                frame = json.loads(line)
                kind = frame["type"]
                if kind == "done" and steps:
                    return bindings.executor._final_answer(frame["answer"])
                if kind == "error":
                    raise ToolRejected(
                        "step_limit" if frame.get("code") == "step_limit" else "subagent_incomplete"
                    )
                index = frame["index"]
                if type(index) is not int or not 1 <= index <= min(child.max_steps, MAX_STEPS):
                    raise ToolRejected("subagent_protocol_error")
                if kind == "model" and index == len(steps) + 1:
                    request = GenerateInput.model_validate(frame["request"])
                    if request.tools != declarations or request.stream or request.thinking:
                        raise ToolRejected("subagent_protocol_error")
                    step, model_node, response = await self._model(index, request, context, node_id)
                    steps[index] = (step, model_node, response.tool_calls)
                    reply = response.model_dump(mode="json")
                    if step.prepared_request is not None:
                        reply = {
                            "response": reply,
                            "messages": [
                                m.model_dump(mode="json") for m in step.prepared_request.messages
                            ],
                        }
                    await send(reply)
                elif kind == "tools" and index == len(steps) and index in steps:
                    step, model_node, calls = steps[index]
                    if not calls or tuple(
                        ToolCall.model_validate(item) for item in frame["calls"]
                    ) != tuple(calls):
                        raise ToolRejected("subagent_protocol_error")
                    steps[index] = (step, model_node, ())
                    reports = [c for c in calls if c.function.name == "report_to_parent"]
                    if reports:
                        if not child.structured or len(calls) != 1:
                            raise ToolRejected("invalid_report_batch")
                        from compass_agent.tools.normalize import normalize
                        from compass_agent.tools.registry import parse_arguments

                        args = parse_arguments(reports[0].function.arguments)
                        binding = getattr(current_execution.get(), "context_binding", None) or {}
                        if binding.get("answerProtocol") == 3:
                            from jsonschema import Draft202012Validator

                            from compass_agent.tools.parameters import PARAMETERS

                            if not isinstance(args, dict) or not Draft202012Validator(
                                PARAMETERS["report_to_parent"]
                            ).is_valid(args):
                                raise ToolRejected("invalid_parameters")
                        report = REPORT.validate_python(
                            normalize("report_to_parent", args, context)
                        )
                        if isinstance(report, Progress):
                            if index >= child.max_steps:
                                raise ToolRejected("step_limit")
                            if trace and node_id:
                                trace.update(node_id, summary=report.summary)
                            await send(
                                [asdict(ToolResult(reports[0].id, "ok", '{"received":true}'))]
                            )
                        else:
                            child.returned = report.result
                            if trace and model_node:
                                trace.finish(model_node)
                            return report.result.summary
                    else:
                        await send(
                            await self._tools(step, model_node, tuple(calls), context, names, child)
                        )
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
        budget = context.budget if bindings.controlled else None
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

    async def _tools(self, step, node, calls, context, names, child):
        runtime = self.bindings.runtime
        trace = self.bindings.state.trace
        assert runtime is not None
        if step.prepared_request is not None:
            names = names.intersection(t.function.name for t in step.prepared_request.tools)
        if trace and node:
            trace.steps[str(step.id)] = node
            trace.bind_calls(str(step.id), calls, ())

        def started(prepared):
            if trace:
                trace.begin_call(str(step.id), prepared.call_id)

        def event(value):
            self.bindings.publish_execution(value)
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
                results.append(receipt)
            return results

        results = await recorded(
            "tool",
            f"child-tools:{step.index}",
            {"calls": [call.model_dump(mode="json") for call in calls]},
            dispatch,
            list[dict],
        )
        for item in results:
            # 只从宿主接受的回执收集证据，子进程不能扩大可回传集合。
            if item["status"] in {"ok", "empty"} and isinstance(item.get("payload"), dict):
                child.evidence.update(item["payload"].get("evidenceIds", []))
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
