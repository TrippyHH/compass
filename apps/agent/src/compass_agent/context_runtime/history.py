"""从授权的原始 Run 构建上下文。公开会话列表的分页与长度不影响这里。"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select

from compass_agent.context_runtime.source_access import (
    allows,
    final_text,
    read_private,
    save_private,
)
from compass_agent.runtime.entities import (
    AgentAttempt,
    AgentMessage,
    AgentRun,
    AgentSession,
    AgentStep,
)
from compass_agent.runtime.private_state import digest
from compass_agent.runtime.result_index import history_refs
from compass_agent.schemas import ChatMessage

EXCHANGES = "visible-exchanges-v1"


@dataclass(frozen=True, slots=True)
class TurnGroup:
    id: str
    run_id: UUID
    ordinal: int
    messages: tuple[ChatMessage, ...]
    source_deps: tuple[dict, ...] = ()
    ranges: tuple[str, ...] = ()

    def view(self):
        return {
            "groupId": self.id,
            "messages": [m.model_dump(mode="json", exclude_none=True) for m in self.messages],
        }

    @property
    def content_hash(self):
        return digest([self.view(), self.source_deps, self.ranges])


def record_exchange(journal, step, messages):
    """只在真正追加完整工具批时记录一次，不能把每个模型帧的公共前缀当新历史。"""
    if not step.tool_calls or len(step.tool_calls) != len(step.tool_results):
        return
    batch = messages[-(len(step.tool_calls) + 1) :]
    if not batch or batch[0].role != "assistant" or not batch[0].tool_calls:
        return
    if [c.id for c in batch[0].tool_calls] != [m.tool_call_id for m in batch[1:]]:
        return
    with journal.store.transaction() as tx:
        _, run = journal.store.lock(tx, journal.run_id)
        journal.store.require_epoch(run, journal.epoch)
        # 同一逻辑步骤的重复投递使用同一私有键，写入内容不一致时由 Journal 拒绝。
        save_private(
            journal.store,
            tx,
            run,
            f"{EXCHANGES}:{step.id}",
            {
                "ids": [f"{run.id}/root/{step.id}/{n}" for n in range(len(batch))],
                "messages": [m.model_dump(mode="json", exclude_none=True) for m in batch],
            },
            None,
        )


def _actions(store, tx, run):
    """撤权后只保留已接受的主路径动作状态，绝不带出原问题、参数和结果。"""
    records = []
    for step, attempt in tx.execute(
        select(AgentStep, AgentAttempt)
        .join(AgentAttempt, AgentAttempt.id == AgentStep.accepted_attempt_id)
        .where(
            AgentStep.run_id == run.id,
            AgentStep.kind == "tool",
            AgentStep.node_key.like("root/physical:%"),
        )
        .order_by(AgentStep.ordinal)
    ):
        data = store.private.open(run.id, "attempt-input", attempt.input_content)
        result = store.private.open(run.id, "attempt-output", attempt.output_content)["result"]
        if isinstance(result, dict) and data.get("tool"):
            records.append(
                {
                    "name": data["tool"],
                    "callId": step.node_key.split(":", 1)[1],
                    "status": result.get("status"),
                    "cleanup": result.get("cleanup"),
                }
            )
    return records


def _batches(store, tx, run):
    known = set()
    for step in tx.scalars(
        select(AgentStep)
        .where(
            AgentStep.run_id == run.id,
            AgentStep.kind == "model",
            AgentStep.node_key.like("root/model:%"),
            AgentStep.accepted_attempt_id.is_not(None),
        )
        .order_by(AgentStep.ordinal)
    ):
        step_id = step.node_key.split(":", 1)[1]
        item = read_private(store, tx, run.id, f"{EXCHANGES}:{step_id}")
        if item:
            yield item["ids"], [ChatMessage.model_validate(m) for m in item["messages"]]
        elif step.prepared_context:
            # 旧版没有发生位置。只取能逐项匹配工具调用的闭合交换，跳过跨帧重复内容。
            frame = store.private.open(run.id, "model-frame", step.prepared_context)
            if "optimization" in frame["receipt"]:
                continue
            messages = frame["input"]["request"]["messages"]
            for i, m in enumerate(messages):
                calls = m.get("tool_calls") or []
                if not calls or m["role"] != "assistant":
                    continue
                ids = tuple(c["id"] for c in calls)
                following = messages[i + 1 : i + 1 + len(ids)]
                if ids in known or tuple(r.get("tool_call_id") for r in following) != ids:
                    continue
                known.add(ids)
                yield (
                    [f"{run.id}/legacy/{step_id}/{i}"],
                    [ChatMessage.model_validate(v) for v in [m, *following]],
                )


def load_history(store, tx, run, session: AgentSession, trusted):
    groups = []
    refs = []
    actions = []
    # 只按当前主体所属会话和清空上下文的边界取数，不受公开 12 轮 / 32 KiB 限制。
    for old in tx.scalars(
        select(AgentRun)
        .where(
            AgentRun.session_id == session.id,
            AgentRun.ordinal >= session.context_start_ordinal,
            AgentRun.ordinal < run.ordinal,
            AgentRun.status.in_(("completed", "failed", "canceled")),
        )
        .order_by(AgentRun.ordinal)
    ):
        if not old.config_snapshot.get("contextRuntime"):
            continue
        messages = {
            m.role: m
            for m in tx.scalars(
                select(AgentMessage).where(
                    AgentMessage.run_id == old.id, AgentMessage.channel == "conversation"
                )
            )
        }
        deps = tuple(messages["assistant"].source_refs or []) if "assistant" in messages else ()
        if old.status != "completed" or len(messages) != 2 or not allows(store, trusted, deps):
            actions.extend(_actions(store, tx, old))
            continue
        answer = final_text(store, tx, old.id)
        question = (messages["user"].public_content or {}).get("text")
        if not question or not answer:
            continue
        body = [ChatMessage(role="user", content=question)]
        ranges = [f"{old.id}/question"]
        for coordinates, batch in _batches(store, tx, old):
            ranges.extend(coordinates)
            body.extend(batch)
        handles = history_refs(store, tx, old)
        refs.extend(handles)
        missing = [ref for ref in handles if not any(ref in (m.content or "") for m in body)]
        if missing:
            answer += "\n[可用工具原件] " + " ".join(missing)
        body.append(ChatMessage(role="assistant", content=answer))
        ranges.append(f"{old.id}/answer")
        groups.append(
            TurnGroup(
                f"turn-{old.ordinal:03d}", old.id, old.ordinal, tuple(body), deps, tuple(ranges)
            )
        )
    return groups, refs[-3:], actions


def dependencies(groups):
    return list({digest(dep): dep for group in groups for dep in group.source_deps}.values())
