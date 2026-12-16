"""受管主模型步骤单一 Journal 入口与安全观测摘要导出（对应 TECH_DESIGN.md §3.4 & §4.3）。

职责：
- ``call_model()`` 将 ``pipeline.prepare_input`` 包装为 ``frame_factory`` 交给
  ``ExecutionJournal.call``：首次准备时在事务内密封 ``AgentStep.prepared_context``，
  接管或恢复时打开原密封帧而不重算提示词，且派发/复用前均经过权限重验；
- ``observe(receipt)`` 仅输出白名单允许的标量/枚举元数据，绝不泄露正文、变量值或 SQL。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.orm import Session

from compass_agent.context_runtime.contracts import PreparedContext
from compass_agent.llm.contracts import AgentCallResponse
from compass_agent.schemas import GenerateInput


def observe(receipt: dict[str, Any]) -> dict[str, Any]:
    """从装配收据提取满足隐私白名单的低敏标量属性，用于 OTel/Langfuse `context.assemble` span。"""
    prompts_compact = ",".join(
        f"{item['path']}@v{item['version']}"
        for item in receipt.get("promptsUsed", ())
        if isinstance(item, dict)
    )[:256]
    skills_compact = ",".join(str(s) for s in receipt.get("skillsSelected", ()))[:256]
    tools_compact = ",".join(str(t) for t in receipt.get("toolsSelected", ()))[:256]
    drops_compact = ",".join(str(r) for r in receipt.get("dropReasons", ()))[:256]
    return {
        "context_generation": int(receipt.get("generation") or 0),
        "context_policy_version": str(receipt.get("policyVersion") or "")[:64],
        "context_task": str(receipt.get("task") or "")[:32],
        "context_scene": str(receipt.get("scene") or "")[:32],
        "context_phase": str(receipt.get("phase") or "")[:32],
        "context_deliverable": str(receipt.get("deliverable") or "")[:32],
        "prompts_used": prompts_compact,
        "skills_selected": skills_compact,
        "tools_selected": tools_compact,
        "metric_status": str(receipt.get("metricStatus") or "none")[:32],
        "tokens_before": int(receipt.get("tokensBefore") or 0),
        "tokens_after": int(receipt.get("tokensAfter") or 0),
        "tokens_limit": int(receipt.get("tokensLimit") or 0),
        "compaction_count": int(receipt.get("compactionCount") or 0),
        "drop_reasons": drops_compact,
        "assemble_latency_ms": int(receipt.get("latencyMs") or 0),
    }


def frame_from_prepared(
    prepared: PreparedContext,
    *,
    provider_id: str,
    binding_version: int,
) -> dict[str, Any]:
    """将 PreparedContext 序列化为存入 AgentStep.prepared_context 的密封帧。"""
    req_dump = prepared.request.model_dump(
        mode="json",
        exclude={"continuation_token"}
        | {field for field in ("temperature", "top_p") if getattr(prepared.request, field) is None},
    )
    return {
        "schemaVersion": 1,
        "request": req_dump,
        "provider": provider_id,
        "binding": binding_version,
        "receipt": prepared.receipt,
        "selections": [s.to_dict() for s in prepared.selections],
        "compactions": [c.to_dict() for c in prepared.compactions],
    }


async def call_model(
    journal: Any,
    *,
    step_key: str,
    provider_id: str,
    binding_version: int,
    continuation_token: str | None,
    build: Callable[[Session], PreparedContext],
    dispatch: Callable[[GenerateInput, dict[str, Any]], Awaitable[Any]],
    budget: Any = None,
    observation: Any = None,
) -> tuple[AgentCallResponse, dict[str, Any]]:
    """通过 ExecutionJournal 单一入口准备、密封、观测并派发一次受管主模型调用。"""
    holder: dict[str, Any] = {}

    def _frame_factory(tx: Session) -> dict[str, Any]:
        prepared = build(tx)
        frame = frame_from_prepared(
            prepared, provider_id=provider_id, binding_version=binding_version
        )
        holder["frame"] = frame
        holder["request"] = prepared.request
        return frame

    def _receive_frame(frame: dict[str, Any]) -> None:
        holder["frame"] = frame
        if "request" not in holder:
            req_data = dict(frame["request"])
            if continuation_token is not None:
                req_data["continuation_token"] = continuation_token
            holder["request"] = GenerateInput.model_validate(req_data)

    async def _operation() -> AgentCallResponse:
        frame = holder["frame"]
        receipt = frame.get("receipt", {})
        if observation is not None:
            try:
                with observation.child("context.assemble") as span:
                    span.set(**observe(receipt))
            except Exception:
                # 观测失败绝不影响真实模型派发与任务交付
                pass
        return await dispatch(holder["request"], receipt)

    response = await journal.call(
        "model",
        step_key,
        None,
        _operation,
        AgentCallResponse,
        budget=budget,
        frame_factory=_frame_factory,
        receive_frame=_receive_frame,
    )
    receipt = holder.get("frame", {}).get("receipt", {})
    journal.last_context_receipt = receipt
    # 检查点重放时 frame_factory 不再执行，须同步将已密封帧内的语义来源凭据回填到 Run 血缘
    for sref in receipt.get("semanticSourceRefs") or ():
        if isinstance(sref, dict) and sref not in journal.accepted_source_refs:
            journal.accepted_source_refs.append(sref)
    return response, receipt
