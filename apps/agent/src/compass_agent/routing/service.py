"""Thin model-routing flow; no Harness, task dispatch, retries or recovery engine."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid5

from starlette.concurrency import run_in_threadpool

from compass_agent.llm import capabilities as capability_rules
from compass_agent.llm.errors import RuntimeFailure
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models import RoutingGrant
from compass_agent.models.errors import ModelError
from compass_agent.models.repository import ProviderState
from compass_agent.routing.config import POLICY
from compass_agent.routing.dictionary import catalog, features_for
from compass_agent.routing.intent import decision_input, flash_input, from_flash, from_jev
from compass_agent.routing.prompts import MODE_PROMPTS, OFF_TOPIC_PROMPT
from compass_agent.schemas import (
    CallOutcome,
    CallResponse,
    ChatMessage,
    ClassificationEvent,
    GenerateInput,
    Intent,
    MainModelSelection,
    ModelRoute,
    RoutedCallResponse,
    RouteSelectedEvent,
    RoutingFeatures,
    RoutingMetrics,
)
from compass_agent.settings import get_settings

if TYPE_CHECKING:
    from compass_agent.observability.handles import RequestObservation

FALLBACK_CODES = {
    "route_binding_missing",
    "capability_not_supported",
    "response_too_large",
    "model_unavailable",
    "model_timeout",
    "validation_failed",
}

CAPABILITY_LABELS = {
    "sync": "同步调用",
    "stream": "流式输出",
    "tools": "工具调用",
    "thinking": "Thinking",
    "json_output": "JSON 输出",
    "schema_output": "结构化输出",
}


@dataclass(slots=True)
class SelectedRoute:
    """一次 Run 内固定的路由决策：Provider、意图、特征与提示词。

    Run 只在开头分类一次；后续每轮都使用同一个 Provider 与绑定版本。
    """

    state: ProviderState
    intent: Intent
    features: RoutingFeatures
    routing: ModelRoute
    prompt: str
    off_topic: bool
    generate_input: GenerateInput
    deadline_at: datetime
    metrics: RoutingMetrics


def apply_prompt(input_value: GenerateInput, prompt: str, off_topic: bool) -> GenerateInput:
    """替换系统提示词；闲聊场景同时套用固定的禁用工具/限长参数。"""

    updates: dict[str, Any] = {
        "messages": [
            ChatMessage(role="system", content=prompt),
            *[message for message in input_value.messages if message.role != "system"],
        ]
    }
    if off_topic:
        updates.update(
            thinking=False,
            reasoning_effort=None,
            tools=[],
            output_format="text",
            output_schema=None,
            max_tokens=512,
            continuation_token=None,
        )
    return input_value.model_copy(update=updates)


class RoutingService:
    def __init__(self, models, settings=None) -> None:
        self.models = models
        self.settings = settings or get_settings()

    async def provider(self, role: str) -> ProviderState:
        configured = getattr(self.settings, f"compass_routing_{role}_provider_id")
        return await run_in_threadpool(self.models.repository.routing_provider, role, configured)

    async def select_route(
        self,
        *,
        call_id: UUID,
        input_value: GenerateInput,
        selection: MainModelSelection,
        context: Any,
        emit: Callable[[Any], Awaitable[None]] | None = None,
        observation: RequestObservation | None = None,
        deadline_at: datetime | None = None,
        metrics: RoutingMetrics | None = None,
    ) -> SelectedRoute:
        """分类一次并绑定主 Provider，供 Run 与旧单次流程共用。

        JEV 主路失败或置信度不足时兜底 Flash；选模后校验能力与 Chat 可见性。
        """

        parent_deadline_at = deadline_at or (
            datetime.now(UTC) + timedelta(seconds=POLICY.parent_seconds)
        )
        metrics = metrics or RoutingMetrics()
        route = observation.route() if observation is not None else None
        route_finished = False

        def finish_route(*, status: str, error_code: str | None = None) -> None:
            nonlocal route_finished
            if route is None or route_finished:
                return
            route_finished = True
            route.finish(status=status, error_code=error_code)

        async def stage(
            role: str,
            state: ProviderState,
            value: Any,
            stage_deadline_at: datetime,
            kind: str,
        ) -> CallResponse:
            physical_id = call_id if role == "inference" else uuid5(call_id, role)
            grant = (
                RoutingGrant(
                    actor_user_id=context.actor_user_id,
                    scope=context.scope,
                    call_id=physical_id,
                    provider_id=state.id,
                    stage=role,
                )
                if kind == "classifier"
                else None
            )
            # 只有主生成允许一次恢复；分类与决策保持单次尝试，
            # 浏览器不能提高这个预算。
            logical_policy = LogicalPolicy(
                max_attempts=2 if role == "inference" and value.kind == "generate" else 1,
                attempt_timeout_s=POLICY.parent_seconds,
            )
            prepared = await self.models.prepare(
                physical_id,
                state.id,
                value,
                context,
                deadline_at=min(parent_deadline_at, stage_deadline_at),
                grant=grant,
                logical_policy=logical_policy,
                observation=observation,
                stage=role,
            )
            result = await self.models.run(
                prepared,
                logical_policy=logical_policy,
                emit=emit if role == "inference" else None,
            )
            if kind == "classifier":
                metrics.classification_calls.append(
                    CallOutcome.model_validate(
                        result.model_dump(include=set(CallOutcome.model_fields))
                    )
                )
            if result.error_code == "record_write_failed":
                raise ModelError("record_write_failed", "调用结果可能已产生，请按调用 ID 核对。")
            return result

        classification_cutoff = min(
            parent_deadline_at - timedelta(seconds=1),
            datetime.now(UTC) + timedelta(seconds=POLICY.classification_seconds),
        )

        def stage_deadline(seconds: float) -> datetime:
            return min(classification_cutoff, datetime.now(UTC) + timedelta(seconds=seconds))

        try:
            intent: Intent | None = None
            if self.settings.compass_routing_mode == "jev_with_flash":
                metrics.fallback_reason = "jev_unavailable"
                try:
                    jev_state = await self.provider("jev")
                    if emit:
                        await emit(ClassificationEvent(call_id=call_id, stage="jev"))
                    decision = await stage(
                        "intent_jev",
                        jev_state,
                        decision_input(input_value),
                        stage_deadline(POLICY.jev_seconds),
                        "classifier",
                    )
                    intent = from_jev(decision)
                    if intent is None:
                        metrics.fallback_reason = "jev_unavailable_or_uncertain"
                except ModelError as exc:
                    if exc.code not in FALLBACK_CODES:
                        raise
            elif self.settings.compass_routing_mode != "flash_only":
                raise ModelError("route_binding_missing", "路由分类模式不可用。")

            if intent is None:
                flash_state = await self.provider("flash")
                if emit:
                    await emit(ClassificationEvent(call_id=call_id, stage="flash"))
                prediction = await stage(
                    "intent_flash",
                    flash_state,
                    flash_input(input_value),
                    stage_deadline(POLICY.flash_seconds),
                    "classifier",
                )
                intent = from_flash(prediction)
                metrics.classifier_source = "flash"
            else:
                metrics.classifier_source = "jev"
                metrics.fallback_reason = None

            features = features_for(intent)
            # SC-39 是非业务闲聊：固定走 Flash 范围提示词、零工具、短回答。
            off_topic = intent.scene_id == "SC-39"
            state: ProviderState
            if off_topic:
                state = await self.provider("flash")
                reason = "off_topic_flash"
                if not state.chat_visible:
                    raise ModelError("route_binding_missing", "范围引导模型未启用 Chat。")
            elif selection.mode == "fixed":
                if selection.provider_id is None:
                    raise ModelError("model_unavailable", "当前没有满足任务要求的可用模型。")
                try:
                    state = await run_in_threadpool(
                        self.models.repository.provider, selection.provider_id
                    )
                except ModelError as exc:
                    if exc.code != "not_found":
                        raise
                    raise ModelError(
                        "model_unavailable", "当前没有满足任务要求的可用模型。"
                    ) from exc
                reason = "user_fixed_main_model"
                if not state.enabled or not state.chat_visible:
                    raise ModelError("model_unavailable", "当前没有满足任务要求的可用模型。")
            else:
                role = "pro" if features.difficulty in {"L2", "L3"} else "flash"
                state = await self.provider(role)
                reason = "difficulty_" + features.difficulty
                if not state.chat_visible:
                    raise ModelError("route_binding_missing", "自动选模模型未启用 Chat。")

            # 选模后统一做能力校验，再按响应方式选择代码内提示词。
            self._require_capabilities(state, features)
            prompt = OFF_TOPIC_PROMPT if off_topic else MODE_PROMPTS[features.response_mode]
            generated = apply_prompt(input_value, prompt, off_topic)
            self._preflight(state, generated)
            routing = ModelRoute(
                mode=selection.mode,
                provider_id=state.id,
                model=state.api_model,
                reason=reason,
                dictionary_version=catalog()[0],
                routing_version=POLICY.version,
            )
            route_values = {
                "category_id": intent.category_id,
                "scene_id": intent.scene_id,
                "difficulty": features.difficulty,
                "mode": selection.mode,
                "provider_id": str(state.id),
                "model": state.api_model,
                "reason": reason,
                "dictionary_version": catalog()[0],
                "routing_version": POLICY.version,
            }
            if route is not None:
                route.set(**route_values)
            if observation is not None:
                observation.set(
                    route_mode=selection.mode,
                    category_id=intent.category_id,
                    scene_id=intent.scene_id,
                    difficulty=features.difficulty,
                    provider_id=str(state.id),
                    model=state.api_model,
                    route_reason=reason,
                    dictionary_version=catalog()[0],
                    routing_version=POLICY.version,
                )
            finish_route(status="completed")
            if emit:
                await emit(
                    RouteSelectedEvent(
                        call_id=call_id,
                        intent=intent,
                        features=features,
                        routing=routing,
                    )
                )
            return SelectedRoute(
                state=state,
                intent=intent,
                features=features,
                routing=routing,
                prompt=prompt,
                off_topic=off_topic,
                generate_input=generated,
                deadline_at=parent_deadline_at,
                metrics=metrics,
            )
        finally:
            finish_route(status="failed", error_code="route_unavailable")

    async def run(
        self,
        command,
        context,
        emit: Callable[[Any], Awaitable[None]] | None = None,
        observation: RequestObservation | None = None,
    ) -> RoutedCallResponse:
        loop = asyncio.get_running_loop()
        started = loop.time()
        response = RoutedCallResponse(call_id=command.call_id, status="failed")
        metrics = response.metrics

        async def stage_inference(selected: SelectedRoute) -> CallResponse:
            physical_id = command.call_id
            logical_policy = LogicalPolicy(max_attempts=2, attempt_timeout_s=POLICY.parent_seconds)
            prepared = await self.models.prepare(
                physical_id,
                selected.state.id,
                selected.generate_input,
                context,
                deadline_at=selected.deadline_at,
                grant=None,
                logical_policy=logical_policy,
                observation=observation,
                stage="inference",
            )
            result = await self.models.run(prepared, logical_policy=logical_policy, emit=emit)
            if result.error_code == "record_write_failed":
                raise ModelError("record_write_failed", "调用结果可能已产生，请按调用 ID 核对。")
            return result

        try:
            async with asyncio.timeout_at(started + POLICY.parent_seconds):
                selected = await self.select_route(
                    call_id=command.call_id,
                    input_value=command.input,
                    selection=command.selection(),
                    context=context,
                    emit=emit,
                    observation=observation,
                    metrics=metrics,
                )
                response.intent = selected.intent
                response.features = selected.features
                response.routing = selected.routing
                result = await stage_inference(selected)
                response.result = result
                response.status = result.status
                response.error_code = result.error_code
        except ModelError as exc:
            if exc.code == "call_already_exists":
                raise
            response.error_code = exc.code
        except TimeoutError:
            response.error_code = "model_timeout"
        finally:
            metrics.duration_ms = max(0, int((loop.time() - started) * 1000))
            usages = [item.usage for item in metrics.classification_calls]
            if response.result is not None:
                usages.append(response.result.usage)
            metrics.usage_complete = bool(usages) and all(
                usage.input_tokens is not None and usage.output_tokens is not None
                for usage in usages
            )
        return response

    def _require_capabilities(self, state: ProviderState, features: RoutingFeatures) -> None:
        capabilities = capability_rules.resolve(self.models.spec_for(state))
        for name in features.required_capabilities:
            capability = getattr(capabilities, name, None)
            if capability is None or capability.state != "supported":
                label = CAPABILITY_LABELS.get(name, name)
                raise ModelError(
                    "capability_not_supported",
                    f"当前模型不支持本任务要求的“{label}”，请选择其他模型。",
                )

    def _preflight(self, state: ProviderState, value) -> None:
        try:
            capability_rules.validate_input(self.models.spec_for(state), value, "verified")
        except RuntimeFailure as exc:
            code = (
                "capability_not_supported"
                if exc.error.code == "capability_not_supported"
                else "validation_failed"
            )
            raise ModelError(code, "当前模型无法接受该输入或能力组合。") from exc
