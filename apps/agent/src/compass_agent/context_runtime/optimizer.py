"""协调一次请求的历史选择、计量、交接和冻结，不改变用户可回看的原始消息。"""

import asyncio

from compass_agent.context_runtime.compaction import compact, measure, recent_turns, summary_message
from compass_agent.context_runtime.contracts import OptimizedFrame
from compass_agent.context_runtime.history import TurnGroup, dependencies
from compass_agent.context_runtime.optimization_calls import OptimizationCalls
from compass_agent.context_runtime.selection import Selection
from compass_agent.harness.context import ContextLimit
from compass_agent.llm.continuation import canonical
from compass_agent.promptops.errors import PromptError
from compass_agent.runtime.private_state import digest
from compass_agent.schemas import RUN_CONTEXT_MESSAGES, ChatMessage


def fingerprint(draft):
    # 冻结前再装配一次，检测异步优化期间工作区、模型或工具声明的变化。
    return digest(
        [
            draft.request.model_dump(mode="json", exclude={"continuation_token"}),
            draft.fixed_count,
            draft.extra_bytes,
            draft.limit,
        ]
    )


def history_messages(groups, thinking):
    messages = []
    for g in groups:
        for msg in g.messages:
            if thinking and (msg.role == "tool" or msg.tool_calls):
                # 旧轮没有私有推理签名，按带角色和调用 ID 的历史数据交给新请求。
                msg = ChatMessage(
                    role="user",
                    content=canonical(
                        {
                            "source": "historyToolExchange",
                            "turn": g.id,
                            "message": msg.model_dump(mode="json", exclude_none=True),
                        }
                    ).decode(),
                )
            messages.append(msg)
    return messages


def closed_batches(active, run_id):
    # 最后一批尚待主模型消费。只提取之前连续且调用 ID 完全配对的交换。
    positions = [i for i, m in enumerate(active) if m.role == "assistant" and m.tool_calls]
    batches, saved = [], []
    current = list(active)
    for i in positions[:-1]:
        ids = [c.id for c in active[i].tool_calls or []]
        batch = active[i : i + 1 + len(ids)]
        if [m.tool_call_id for m in batch[1:] if m.role == "tool"] != ids:
            continue
        key = "active-" + digest([i, ids])[:20]
        batches.append(TurnGroup(key, run_id, 0, tuple(batch), (), (key,)))
        saved.append({"position": i, "messages": batches[-1].view()["messages"]})
        current[i : i + len(batch)] = [None] * len(batch)
    return batches, [m for m in current if m is not None], saved


def describe(info):
    choice = info["selection"]
    usage = info["measuredUsage"]
    if not info.get("triggered"):
        return None
    assessed = (
        len(choice["kept"])
        + len(choice["dropped"])
        - len(choice["protected"])
        - len(choice["unjudged"])
    )
    label = (
        f"历史选择 · 评估 {assessed} 轮，移出 {len(choice['dropped'])} 轮，"
        f"保护最近 {len(choice['protected'])} 轮"
    )
    if choice["unjudged"]:
        label += f"，未判断 {len(choice['unjudged'])} 轮保留"
    label += f" · {usage['before']:,} → {usage['after']:,}（输入估算）"
    if summary := info.get("summary"):
        label += (
            f" · 摘要覆盖 {len(summary['selectedGroupIds'])} 组，"
            f"回填 {len(info['tailGroupIds'])} 轮"
        )
    elif info.get("summaryFailed"):
        label += " · 摘要不可用，保留原文"
    return label


class Optimizer:
    def __init__(self, journal, service, trusted, control, budget, question):
        self.journal = journal
        self.selection = Selection(journal.history_groups, question, journal.prior_actions)
        self.calls = OptimizationCalls(journal, service, trusted, control, budget)
        self.plain_tool_prefix = False
        self.summary = None
        self.failed = set()

    async def before_route(self):
        self.calls.sources = dependencies(self.selection.groups)
        await self.selection.advance(self.calls)

    def restore(self, receipt):
        self.selection.restore(receipt["selection"])
        self.calls.restore(receipt["attemptRefs"])
        self.summary = receipt.get("summary")
        self.plain_tool_prefix = receipt["plainToolPrefix"]
        if receipt.get("failedKey"):
            self.failed.add(receipt["failedKey"])

    async def optimize(self, draft, route, limits, previous):
        value = draft.request
        self.calls.route = route
        limit = draft.limit
        watermark = limit * 7 // 10
        fixed = value.messages[: draft.fixed_count]
        continuing = bool(value.continuation_token)
        prior = (previous or {}).get("optimization", {}) if continuing else {}
        start = prior.get("activeStart", len(fixed))
        active = list(value.messages[start:])
        # 原生续轮携带的是已压缩的前缀。还原闭合批后按内容差集交接，避免第二次压缩漏掉第一批。
        for saved in prior.get("active", ()):
            index = saved["position"]
            active[index:index] = [ChatMessage.model_validate(m) for m in saved["messages"]]
        if self.plain_tool_prefix and value.thinking:
            value = value.model_copy(update={"thinking": False, "reasoning_effort": None})
        if self.selection.actions and not continuing:
            active.insert(
                0,
                ChatMessage(
                    role="user",
                    content=canonical(
                        {"source": "priorActionStatus", "actions": self.selection.actions}
                    ).decode(),
                ),
            )
        extra = draft.extra_bytes - draft.continuation_bytes

        def frame(history, current, summary=None):
            prefix = [*fixed]
            if summary:
                prefix.append(summary_message(summary))
            prefix.extend(history_messages(history, value.thinking))
            assembled = [*prefix, *current]
            if continuing and assembled == value.messages and size(value) <= limit:
                return value
            update = {"messages": assembled, "continuation_token": None}
            if any(m.role == "tool" for m in current):
                update.update(thinking=False, reasoning_effort=None)
            return value.model_copy(update=update)

        def size(request):
            return measure(request, draft.extra_bytes if request.continuation_token else extra)

        def legal(request):
            return len(request.messages) <= RUN_CONTEXT_MESSAGES and size(request) <= limit

        def below(groups):
            request = frame(groups, active)
            return len(request.messages) < RUN_CONTEXT_MESSAGES and size(request) < watermark

        selection = self.selection
        raw = frame(selection.groups, active)
        chosen = selection.retained
        pressure = not below(chosen)
        if pressure and not selection.stopped:
            self.calls.sources = dependencies(selection.groups)
            await selection.advance(
                self.calls,
                below=below,
                observations=[
                    m.model_dump(mode="json", exclude_none=True) for m in active if m.role != "user"
                ],
            )
            chosen = selection.retained
        request = frame(chosen, active)
        summary = None
        failed_key = None
        tail = []
        before = size(raw)
        selected_size = size(request)
        triggered = pressure or selection.reason != "below_threshold"
        self.calls.sources = dependencies(chosen)
        # 已消费的工具批可以交接，最后一个待消费批的助手消息和全部回执必须一起保留。
        closed, saved_batches = [], []
        current = active
        if not below(chosen):
            closed, current, saved_batches = closed_batches(active, self.journal.run_id)
        recoverable = [*chosen, *closed]
        if recoverable and not below(chosen):
            failed_key = digest([selection.question, [g.content_hash for g in recoverable], limit])
            if failed_key not in self.failed:
                try:
                    policy = await asyncio.to_thread(
                        self.journal.prompt, "support/context/compaction.md"
                    )
                    budget = self.calls.budget
                    profile = (
                        next(
                            (
                                p
                                for p in budget.profiles
                                if p.kind == "generate"
                                and p.provider_id == route.provider_id
                                and p.binding_version == route.binding_version
                            ),
                            None,
                        )
                        if budget
                        else None
                    )
                    summary = await compact(
                        self.calls,
                        recoverable,
                        question=selection.question,
                        policy=policy,
                        limits=limits,
                        capacity=limit,
                        profile_limit=profile.output_tokens if profile else (0 if budget else None),
                        profile_input=profile.input_tokens if profile else None,
                        previous=self.summary,
                        omitted=selection.snapshot()["dropped"],
                    )
                except PromptError:
                    summary = None
                if not summary:
                    self.failed.add(failed_key)
            if summary:
                self.summary = summary
                failed_key = None
                request = frame([], current, summary)
                remaining = max(0, min(limit // 5, watermark - 1 - size(request)))
                tail = recent_turns(selection.groups, set(summary["selectedGroupIds"]), remaining)
                request = frame(tail, current, summary)
                while tail and (not legal(request) or size(request) >= watermark):
                    tail.pop(0)
                    request = frame(tail, current, summary)
                active = current
        if not legal(request):
            raise ContextLimit()
        if not request.continuation_token and any(m.role == "tool" for m in request.messages):
            self.plain_tool_prefix = True
        info = {
            "schemaVersion": 1,
            "selection": selection.snapshot(),
            "summary": summary,
            "tailGroupIds": [g.id for g in tail],
            "attemptRefs": self.calls.receipts.copy(),
            "activeStart": len(request.messages) - len(active),
            "fixedCount": len(fixed),
            "plainToolPrefix": self.plain_tool_prefix,
            "active": saved_batches if summary else [],
            "activeIds": [g.id for g in closed] if summary else [],
            "sourceDeps": self.calls.sources,
            "triggered": triggered,
            "summaryFailed": bool(failed_key),
            "failedKey": failed_key,
            "measuredUsage": {
                "before": before,
                "selected": selected_size,
                "after": size(request),
                "limit": limit,
                "watermark": watermark,
            },
        }
        # 保存原始候选中未直接进窗的整轮，避免只对摘要后的窗口做回放。
        visible = {g.id for g in (tail if summary else chosen)}
        excluded = tuple(g for g in selection.groups if g.id not in visible)
        if summary:
            excluded += tuple(closed)
        return OptimizedFrame(request, fingerprint(draft), info, excluded)
