"""独立的选择、摘要调用。复用模型授权、物理尝试计费和现有 Journal。"""

import asyncio
from time import monotonic
from typing import TYPE_CHECKING
from uuid import uuid5

if TYPE_CHECKING:
    from compass_agent.runtime.context import RunRoute

from compass_agent.context_runtime.pipeline import FRAME_BYTE_LIMIT
from compass_agent.context_runtime.source_access import allows, require_run_sources
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models import RoutingGrant
from compass_agent.models.errors import ModelError
from compass_agent.models.service import ModelInvocationCanceled
from compass_agent.promptops.errors import PromptError
from compass_agent.runtime.private_state import digest
from compass_agent.tools.contracts import PhaseCanceled, ResourceUnconfirmed

FIELDS = ("tokens", "cost_microusd", "attempts", "unknown_attempts")


class OptimizationCalls:
    def __init__(self, journal, service, trusted, control, budget):
        self.journal, self.service, self.trusted = journal, service, trusted
        self.control, self.budget = control, budget
        self.decision_budget = budget
        self.decision = None
        self.route: RunRoute | None = None
        self.sources = []
        self.receipts: dict[str, dict] = {}

    @property
    def deadline(self):
        return self.control.phase_deadline or self.control.deadline_at

    async def decision_config(self):
        if self.decision:
            return self.decision
        profiles = (
            self.budget.profiles
            if self.budget
            else self.journal.store.source_settings.compass_autonomy_model_profiles
        )
        options = [p for p in profiles if p.kind == "decision"]
        if not options:
            return None
        try:
            provider, model = await self.service.routing.provider("jev")
            profile = next(
                (p for p in options if p.provider_id == provider and p.sdk_model == model), None
            )
            if not profile:
                return None
            policy = await asyncio.to_thread(self.journal.prompt, "support/context/selection.md")
        except (ModelError, PromptError, TimeoutError):
            return None
        if self.decision_budget is None:
            # 普通聊天没有受管主预算，仍为每次 JEV 调用核对绑定、预留并记账。
            from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits

            settings = self.journal.store.source_settings
            self.decision_budget = AutonomyBudget(
                tuple(options),
                AutonomyLimits(
                    tokens=settings.compass_autonomy_token_budget,
                    cost_microusd=settings.compass_autonomy_cost_budget_microusd,
                ),
            )
        self.provider, self.binding = provider, profile.binding_version
        version = [str(provider), self.binding, self.journal.context_binding["generation"], model]
        self.decision = (policy, version, min(FRAME_BYTE_LIMIT, profile.input_tokens))
        return self.decision

    async def decide(self, request, deadline, fingerprint):
        return await self._call(
            "history_select", self.provider, self.binding, request, deadline, fingerprint
        )

    async def summarize(self, request, fingerprint):
        assert self.route is not None
        return await self._call(
            "history_summary",
            self.route.provider_id,
            self.route.binding_version,
            request,
            min(self.deadline - 1, monotonic() + 25),
            fingerprint,
        )

    def restore(self, receipts):
        # 接管时旧主帧无需重跑整理。恢复主帧前已接受的优化开销，避免重复扣减。
        for key, receipt in receipts.items():
            budget = self.decision_budget if key.startswith("root/history_select:") else self.budget
            if key not in self.receipts and budget:
                for name, value in receipt["usage"].items():
                    setattr(budget, name, getattr(budget, name) + value)
            self.receipts[key] = receipt

    async def _call(self, kind, provider, binding, request, deadline, fingerprint):
        budget = self.decision_budget if kind == "history_select" else self.budget
        journal = self.journal
        import json

        from compass_agent.context_security.guard import RuleDetector, protect
        from compass_agent.context_security.redactor import sanitize

        # 历史筛选和摘要也是模型出口。保留原有 JSON 结构及决策关联键。
        def guard(value):
            if isinstance(value, dict):
                return {
                    key: guard(v)
                    if key not in {"content", "arguments", "previousSummary", "fragment"}
                    else protect(
                        v, "observation", RuleDetector().detect, lambda *_: None, wrap=False
                    )
                    if isinstance(v, str)
                    else guard(v)
                    for key, v in value.items()
                }
            if isinstance(value, list):
                return [guard(v) for v in value]
            return sanitize(value, [])

        if request.kind == "decision":
            request = request.model_copy(update={"state": guard(request.state)})
        else:
            last = request.messages[-1]
            clean = guard(json.loads(last.content))
            request = request.model_copy(
                update={
                    "messages": [
                        *request.messages[:-1],
                        last.model_copy(
                            update={
                                "content": json.dumps(
                                    clean, ensure_ascii=False, separators=(",", ":")
                                )
                            }
                        ),
                    ]
                }
            )
        data = request.model_dump(mode="json", exclude_none=True)
        inputs = {
            "provider": str(provider),
            "binding": binding,
            "request": data,
            "fingerprint": fingerprint,
            "generation": journal.context_binding["generation"],
        }
        key = "root/" + kind + ":" + digest(inputs)
        call_id = uuid5(journal.run_id, key)
        decision = kind == "history_select"
        if budget and budget.reason:
            return {"reason": "unavailable"}
        if deadline <= monotonic():
            return {"reason": "timeout"}

        async def recheck():
            self.control.require_running()
            grants = await journal.capabilities() if journal.capabilities else {}
            if (
                not grants.get("model")
                or not grants.get("analysis")
                or not await asyncio.to_thread(
                    allows,
                    journal.store,
                    self.trusted,
                    self.sources,
                    epoch=journal.epoch,
                    raise_unavailable=True,
                )
            ):
                raise ModelError("source_access_denied", 403)
            # 摘要还可能包含本轮已完成工具的观察，派发前同样要检查本轮来源。
            await asyncio.to_thread(
                require_run_sources,
                journal.store,
                journal.run_id,
                self.trusted,
                epoch=journal.epoch,
            )

        async def invoke():
            models = self.service.models
            stage = models.stage
            before = {k: getattr(budget, k) for k in FIELDS} if budget else {}
            started = monotonic()
            # 实际 usage 与保守扣账分开保存。未知用量不能对外显示成已计费 token。
            outcome: dict = {"providerUsage": None}
            try:
                models.stage = "intent_jev" if decision else "inference"
                grant = (
                    RoutingGrant(
                        self.trusted.actor_user_id,
                        self.trusted.scope,
                        call_id,
                        provider,
                        "decision",
                    )
                    if decision
                    else None
                )
                prepared = await models.prepare(
                    call_id,
                    provider,
                    request,
                    self.trusted,
                    deadline=deadline,
                    grant=grant,
                    expected_binding_version=binding,
                )
                result = await models.run(
                    prepared,
                    request,
                    emit=None,
                    attempt_budget=budget,
                    logical_policy=LogicalPolicy(max_attempts=1),
                )
                if usage := getattr(result, "usage", None):
                    outcome["providerUsage"] = usage.model_dump(mode="json")
                if result.error_code in {"record_write_failed", "execution_fenced"}:
                    raise ModelError(result.error_code, 503)
                if result.error_code == "resource_cleanup_failed":
                    raise ResourceUnconfirmed("model cleanup unconfirmed")
                if result.status != "completed":
                    outcome["reason"] = result.error_code or "incomplete"
                elif decision:
                    outcome["answers"] = {
                        k: v.model_dump(mode="json") for k, v in (result.answers or {}).items()
                    }
                elif (
                    result.finish_reason == "stop" and not result.tool_calls and result.text.strip()
                ):
                    outcome["text"] = result.text.strip()
                else:
                    outcome["reason"] = (
                        "truncated" if result.finish_reason == "length" else "incomplete"
                    )
            except ModelInvocationCanceled as exc:
                raise PhaseCanceled(cleanup_confirmed=exc.cleanup_confirmed) from None
            except (TimeoutError, ModelError) as exc:
                if isinstance(exc, ModelError) and exc.code in {
                    "record_write_failed",
                    "execution_fenced",
                }:
                    raise
                outcome["reason"] = getattr(exc, "code", "timeout")
            finally:
                models.stage = stage
                # 选择/摘要拒绝预留不能终止主任务，实际超出承诺的用量仍按原策略停止。
                if budget and budget.reason in {
                    "model_budget_unavailable",
                    "token_budget",
                    "cost_budget",
                }:
                    budget.reason = None
            return {
                **outcome,
                "attempt": str(journal.active_attempt.get()),
                "usage": {k: getattr(budget, k) - v for k, v in before.items()},
                "durationMs": int((monotonic() - started) * 1000),
            }

        response = await journal.call(
            kind,
            key,
            inputs,
            invoke,
            dict,
            budget=budget if key not in self.receipts else None,
            revalidate=recheck,
            yield_boundary=False,
        )
        self.receipts[key] = {
            k: response[k] for k in ("attempt", "durationMs", "usage", "providerUsage")
        }
        return response
