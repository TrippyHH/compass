"""Single-call admission and execution; batch scheduling lives in batch.py."""

import asyncio
from contextlib import asynccontextmanager, nullcontext
from dataclasses import replace
from functools import partial
from time import monotonic
from typing import Any, cast
from uuid import uuid4

from jsonschema import Draft202012Validator

from compass_agent.execution_context import current_execution, recorded
from compass_agent.observability.privacy import tool_label, tool_operation
from compass_agent.schemas import ToolCall
from compass_agent.tools.artifacts import ArtifactStore
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    InProcessBinding,
    McpBinding,
    PhaseCanceled,
    PreparedToolCall,
    ResourceUnconfirmed,
    SandboxBinding,
    StopRequested,
    ToolBackend,
    ToolBusinessStopped,
    ToolExecutionContext,
    ToolExecutionEvent,
    ToolExecutionResult,
    ToolRejected,
    json_bytes,
)
from compass_agent.tools.registry import ToolRegistry, bounded_payload


class ExecutionSlots:
    def __init__(self, process_limit: int = 4, run_limit: int = 2):
        self.process_limit = process_limit
        self.run_limit = run_limit
        self._active: dict[str, object] = {}
        self._quarantined: dict[str, tuple[str, str | None]] = {}
        self._changed = asyncio.Condition()

    @property
    def active(self) -> int:
        return len(self._active)

    @property
    def quarantined(self) -> int:
        return len(self._quarantined)

    @asynccontextmanager
    async def acquire(self, context: ToolExecutionContext):
        token = str(uuid4())
        async with self._changed:
            while (
                len(self._active) >= self.process_limit
                or sum(value == context.run_id for value in self._active.values()) >= self.run_limit
            ):
                context.require_running()
                async with asyncio.timeout(context.control.remaining):
                    await self._changed.wait()
            context.require_running()
            self._active[token] = context.run_id
        try:
            yield token
        finally:
            async with self._changed:
                if token not in self._quarantined:
                    self._active.pop(token, None)
                self._changed.notify_all()

    def quarantine(self, token: str, execution_id: str, environment: str | None = None) -> None:
        self._quarantined[token] = (execution_id, environment)

    def pending(self, environment: str) -> set[str]:
        return {
            identifier for identifier, kind in self._quarantined.values() if kind == environment
        }

    async def confirm_cleanup(self, execution_id: str, *, environment: str | None = None) -> None:
        async with self._changed:
            for token, (identifier, kind) in tuple(self._quarantined.items()):
                if identifier == execution_id and (environment is None or kind == environment):
                    self._quarantined.pop(token)
                    self._active.pop(token, None)
            self._changed.notify_all()


class CallControl:
    """A tool has its own deadline; the Run owns cancellation of the whole batch."""

    def __init__(self, parent, deadline: float):
        self.parent = parent
        self.id = parent.id
        self.deadline_at = deadline
        self.phase_deadline = deadline
        self.cleanup_confirmed = True

    @property
    def stop_reason(self):
        return self.parent.stop_reason

    @property
    def remaining(self) -> float:
        return max(0, self.deadline_at - asyncio.get_running_loop().time())

    def require_running(self) -> None:
        self.parent.require_running()
        if self.remaining <= 0:
            raise TimeoutError()

    def mark_cleanup_unconfirmed(self) -> None:
        self.cleanup_confirmed = False
        self.parent.mark_cleanup_unconfirmed()

    async def perform(self, operation, *, timeout_s=None):
        self.require_running()
        timeout = timeout_s if timeout_s is not None and timeout_s < self.remaining else None
        async with asyncio.timeout(timeout):
            return await operation()


class ToolDispatcher:
    def __init__(
        self,
        registry: ToolRegistry,
        slots: ExecutionSlots,
        artifacts: ArtifactStore,
        *,
        sandbox: ToolBackend | None = None,
        mcp: ToolBackend | None = None,
    ):
        self.registry, self.slots, self.artifacts = registry, slots, artifacts
        self.sandbox, self.mcp = sandbox, mcp

    def prepare(self, call: ToolCall, context: ToolExecutionContext) -> PreparedToolCall:
        context.require_running()
        tool = self.registry.resolve(call.function.name)
        if context.caller == "model" and (
            tool.definition is None or tool.name not in context.visible_names
        ):
            raise ToolRejected("tool_not_exposed")
        try:
            from compass_agent.tools.catalog import TOOLS
            from compass_agent.tools.registry import parse_arguments

            spec = next((s for s in TOOLS if s.name == tool.name), None)
            args = (
                parse_arguments(call.function.arguments)
                if spec
                else tool.parse_arguments(call.function.arguments)
            )
            binding = getattr(current_execution.get(), "context_binding", None) or {}
            if tool.definition:
                error = next(
                    Draft202012Validator(tool.definition.function.parameters).iter_errors(
                        cast(Any, args)
                    ),
                    None,
                )
                if error:
                    # 只有历史协议和工作流可以尝试原参数格式，仍须经过原完整 Schema。
                    if not spec or (
                        context.caller == "model" and binding.get("answerProtocol") == 3
                    ):
                        raise ToolRejected("invalid_parameters")
                    from compass_agent.tools.catalog_contracts import CatalogContext

                    legacy = spec.internal_definition(CatalogContext(frozenset()))
                    if not legacy or not Draft202012Validator(legacy.function.parameters).is_valid(
                        cast(Any, args)
                    ):
                        raise ToolRejected("invalid_parameters")
            if spec:
                ctx = replace(context, call_id=call.id)
                normalized = spec.normalize_input(args, ctx)
                args = tool.parse_arguments(json_bytes(normalized).decode())
            tool.authorize(args, replace(context, call_id=call.id))
            return PreparedToolCall(call.id, tool, args)
        except ToolRejected:
            raise
        except (ValueError, KeyError, TypeError, RecursionError) as error:
            raise ToolRejected("invalid_parameters") from error

    def admission(
        self, prepared: PreparedToolCall, context: ToolExecutionContext
    ) -> ToolExecutionResult | None:
        context.require_running()
        context = replace(context, call_id=prepared.call_id)
        tool = prepared.tool
        tool.authorize(prepared.args, context)
        if tool.policy.approval == "required" or prepared.approval is not None:
            journal = current_execution.get()
            if journal and journal.approves(prepared, context.step_id):
                return None
            if prepared.approval:
                proposal, private = prepared.approval.proposal, prepared.approval.private
            elif tool.prepare_proposal:
                proposal, private = tool.prepare_proposal(prepared.args, context), {}
            else:
                raise ToolRejected("tool_approval_unavailable")
            if journal:
                journal.pending_proposal = {
                    **private,
                    "toolName": tool.name,
                    "callId": prepared.call_id,
                    "stepId": str(context.step_id),
                    "args": prepared.args,
                    "proposal": proposal.model_dump(mode="json", by_alias=True),
                }
            return ToolExecutionResult(prepared.call_id, "waiting", proposal=proposal)
        if tool.binding is None:
            return ToolExecutionResult(prepared.call_id, "rejected", reason_code="tool_unavailable")
        return None

    async def prepare_approval(self, prepared, context):
        prepare = prepared.tool.prepare_approval
        if prepare is None or prepared.approval is not None:
            return prepared
        journal = current_execution.get()
        if journal and journal.approves(prepared, context.step_id):
            return prepared
        approval = await prepare(prepared.args, replace(context, call_id=prepared.call_id))
        return replace(prepared, approval=approval)

    async def revalidate(self, prepared, context):
        context.require_running()
        if prepared.tool.revalidate is not None:
            async with asyncio.timeout(context.control.remaining):
                await prepared.tool.revalidate(context)
            context.require_running()

    async def execute(
        self, prepared: PreparedToolCall, context: ToolExecutionContext
    ) -> ToolExecutionResult:
        start = monotonic()
        context = replace(context, call_id=prepared.call_id)
        receipt = None
        result: ToolExecutionResult | None = None
        try:
            await self.revalidate(prepared, context)
            prepared = await self.prepare_approval(prepared, context)
            result = self.admission(prepared, context)
            if result is not None:
                return result
            orchestration = (
                isinstance(prepared.tool.binding, InProcessBinding)
                and prepared.tool.binding.orchestrates
            )
            async with nullcontext(None) if orchestration else self.slots.acquire(context) as slot:
                await self.revalidate(prepared, context)
                result = self.admission(prepared, context)
                if result is not None:
                    return result
                if not context.search_dispatch:
                    context.budget.start_tool()
                    context.on_start(prepared)
                control = CallControl(
                    context.control,
                    min(
                        context.control.deadline_at,
                        context.control.deadline_at
                        if orchestration
                        else asyncio.get_running_loop().time()
                        + (
                            106
                            if isinstance(prepared.tool.binding, SandboxBinding)
                            else prepared.tool.timeout_s
                        ),
                    ),
                )
                call_context = replace(context, control=control)
                try:
                    tool_deadline = (
                        control.deadline_at
                        if control.deadline_at < context.control.deadline_at
                        else None
                    )
                    async with asyncio.timeout_at(tool_deadline):
                        if context.search_dispatch:
                            receipt = await context.search_dispatch(
                                prepared, call_context, lambda: self._invoke(prepared, call_context)
                            )
                        else:
                            receipt = await self._invoke(prepared, call_context)
                except PhaseCanceled as error:
                    receipt = ExecutionReceipt(
                        prepared.call_id,
                        "canceled",
                        "confirmed" if error.cleanup_confirmed else "unconfirmed",
                        reason_code="tool_canceled",
                    )
                except TimeoutError:
                    receipt = ExecutionReceipt(
                        prepared.call_id, "timeout", "unconfirmed", reason_code="tool_timeout"
                    )
                except asyncio.CancelledError:
                    receipt = ExecutionReceipt(
                        prepared.call_id, "canceled", "unconfirmed", reason_code="tool_canceled"
                    )
                except ResourceUnconfirmed:
                    receipt = ExecutionReceipt(
                        prepared.call_id,
                        "unknown",
                        "unconfirmed",
                        reason_code="cleanup_unconfirmed",
                    )
                except ToolRejected as error:
                    receipt = ExecutionReceipt(
                        prepared.call_id, "rejected", "not_started", reason_code=error.code
                    )
                except ToolBusinessStopped:
                    raise
                except Exception:
                    receipt = ExecutionReceipt(
                        prepared.call_id, "error", "unconfirmed", reason_code="tool_failed"
                    )
                if receipt.cleanup == "unconfirmed":
                    if slot is not None:
                        self.slots.quarantine(
                            slot,
                            receipt.execution_id,
                            prepared.tool.binding.environment if prepared.tool.binding else None,
                        )
                    context.control.mark_cleanup_unconfirmed()
                    result = ToolExecutionResult(
                        prepared.call_id, "unknown", "unconfirmed", receipt.reason_code
                    )
                elif control.remaining <= 0:
                    result = ToolExecutionResult(
                        prepared.call_id, "timeout", receipt.cleanup, "tool_timeout"
                    )
                else:
                    context.require_running()
                    result = self._receive(prepared, receipt, context)
                    if prepared.tool.name == "python_analysis":
                        from compass_agent.goal.evidence import accept_effect

                        result = await accept_effect(prepared, context, receipt, result)
                return result
        except ToolRejected as error:
            result = ToolExecutionResult(prepared.call_id, "rejected", reason_code=error.code)
            return result
        except ToolBusinessStopped:
            result = ToolExecutionResult(
                prepared.call_id, "canceled", "confirmed", "tool_business_stopped"
            )
            raise
        except (StopRequested, TimeoutError):
            result = ToolExecutionResult(
                prepared.call_id,
                "canceled",
                cleanup=receipt.cleanup if receipt else "not_started",
                reason_code="run_stopped",
            )
            return result
        finally:
            if result is not None:
                binding = prepared.tool.binding
                context.emit(
                    ToolExecutionEvent(
                        context.run_id,
                        context.step_id,
                        prepared.call_id,
                        prepared.tool.name,
                        binding.environment if binding else "none",
                        prepared.tool.policy.effect,
                        prepared.tool.policy.approval,
                        result.status,
                        result.cleanup,
                        int((monotonic() - start) * 1000),
                        result.reason_code,
                        receipt.environment_id if receipt else None,
                        json_bytes(
                            result.payload
                            if result.payload is not None
                            else {"status": result.status, "code": result.reason_code}
                        ).decode(),
                        operation=tool_operation(prepared.tool.name, prepared.args),
                    )
                )

    async def _invoke(self, prepared, context):
        if prepared.tool.local_effect:
            return await self._invoke_live(prepared, context)
        # 检索会改变下一轮可见声明，回放必须复用已提交结果（含原始耗时）。
        if (
            prepared.tool.name
            in {
                "tool_search",
                "load_skill",
                "memory_save",
                "memory_forget",
                "memory_search",
                "memory_get",
            }
            or not isinstance(prepared.tool.binding, InProcessBinding)
            or prepared.tool.policy.effect in {"external_write", "unknown"}
        ):
            import base64
            from dataclasses import asdict

            async def invoke():
                receipt = await self._invoke_live(prepared, context)
                value = asdict(receipt)
                # 私有物理步骤带回独立 Trace，模型回执和前端事件不含打分。
                if prepared.tool.name in {"memory_search", "memory_get"}:
                    client = getattr(current_execution.get(), "memory_client", None)
                    if client and (trace := client.history.get(str(prepared.call_id))):
                        value["_memory_trace"] = trace
                value["file"] = base64.b64encode(receipt.file).decode() if receipt.file else None
                value["files"] = {k: base64.b64encode(v).decode() for k, v in receipt.files.items()}
                return value

            value = await recorded(
                "tool",
                f"physical:{prepared.call_id}",
                {
                    "tool": prepared.tool.name,
                    "args": prepared.args,
                    "owner": [str(v) for v in context.owner],
                    "actionId": (
                        (
                            current_execution.get().approved_action(prepared, context.step_id) or {}
                        ).get("actionId")
                        if current_execution.get()
                        else None
                    ),
                },
                invoke,
                dict,
                definition=current_execution.get().binding_snapshot(prepared.tool)
                if current_execution.get()
                else None,
            )
            value = dict(value)
            if trace := value.pop("_memory_trace", None):
                if client := getattr(current_execution.get(), "memory_client", None):
                    client.history[str(prepared.call_id)] = trace
            value["file"] = (
                base64.b64decode(value["file"], validate=True) if value["file"] else None
            )
            value["files"] = {
                k: base64.b64decode(v, validate=True) for k, v in value.get("files", {}).items()
            }
            return ExecutionReceipt(**value)
        return await self._invoke_live(prepared, context)

    async def _invoke_live(self, prepared, context):
        binding = prepared.tool.binding
        if isinstance(binding, InProcessBinding):
            invoke = binding.handler
        elif isinstance(binding, SandboxBinding) and self.sandbox:
            invoke = partial(self.sandbox.execute, binding)
        elif isinstance(binding, McpBinding) and self.mcp:
            invoke = partial(self.mcp.execute, binding)
        else:
            raise ToolRejected("tool_backend_unavailable")

        from compass_agent.tools.result_store import govern

        root = context.observation
        # Durable handlers can replay accepted inner operations. The committed tool
        # receipt is observed once by ProgressSink, including across worker handoffs.
        if root is None or current_execution.get() is not None:
            from compass_agent.goal.evidence import invoke_with_evidence

            receipt = await invoke_with_evidence(prepared, context, invoke)
            # 自定义校验器需看到原始结构。只有使用通用体积校验的工具能换成回执。
            if prepared.tool.validate_payload is bounded_payload:
                return await govern(receipt, context, prepared.tool.name)
            return receipt
        # Only a physical backend call opens this span. Preflight rejection and
        # durable replay are handled by the caller before reaching this boundary.
        with root.child(
            "compass.tool.execute",
            tool=tool_label(prepared.tool.name),
            step_id=str(context.step_id),
        ) as span:
            span.native("type", "tool")
            span.set(tool_operation=tool_operation(prepared.tool.name, prepared.args))
            try:
                receipt = await invoke(prepared.args, replace(context, observation=span))
            except ToolBusinessStopped:
                span.set(tool_status="canceled")
                span.complete("canceled")
                raise
            span.set(tool_status=receipt.status)
            if receipt.status not in {"ok", "empty"}:
                span.complete("canceled" if receipt.status == "canceled" else "failed")
            return receipt

    def _receive(self, prepared, receipt, context) -> ToolExecutionResult:
        try:
            payload = (
                prepared.tool.validate_payload(receipt.payload)
                if receipt.payload is not None or receipt.status in {"ok", "empty"}
                else None
            )
        except Exception:
            return ToolExecutionResult(
                prepared.call_id, "error", receipt.cleanup, "invalid_tool_result"
            )
        if receipt.status not in {"ok", "empty"}:
            return ToolExecutionResult(
                prepared.call_id,
                receipt.status,
                receipt.cleanup,
                receipt.reason_code,
                payload=payload,
            )
        refs, artifact_status = (), "none"
        if receipt.files and context.skills and context.skills.active:
            from compass_agent.tools.artifacts import validate_file

            try:
                skills = context.skills
                key = skills.active[-1]
                spec = skills.packages[key].meta
                roles = {a.filename: a.role for a in spec.artifact_specs}
                if (
                    len(receipt.files) > 4
                    or len(receipt.files) + skills.artifact_count > 8
                    or sum(map(len, receipt.files.values())) + len(receipt.file or b"")
                    > 6 * 1024 * 1024 // 5
                ):
                    raise ToolRejected("artifact_limit")
                # 先验证整批内容，避免伪造扩展名使前半批文件提前发布。
                for name, content in receipt.files.items():
                    validate_file(name, content)
                refs = tuple(
                    self.artifacts.register(
                        content,
                        context,
                        name,
                        dict(
                            skill_id=key,
                            skill_generation=skills.generation,
                            skill_title=spec.title,
                            artifact_role=roles.get(name, "attachment"),
                            title=name,
                        ),
                    )
                    for name, content in receipt.files.items()
                )
                artifact_status = "ready"
            except ToolRejected as error:
                artifact_status = error.code
        elif receipt.file is not None:
            try:
                refs = (self.artifacts.register(receipt.file, context),)
                artifact_status = "ready"
            except ToolRejected as error:
                artifact_status = error.code
            except Exception:
                artifact_status = "artifact_receive_failed"
        return ToolExecutionResult(
            prepared.call_id,
            receipt.status,
            receipt.cleanup,
            payload=payload,
            artifacts=refs,
            artifact_status=artifact_status,
        )
