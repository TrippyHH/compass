"""JEV 只裁决当前问题的工作副本，换题仍可从授权原文重新选择。"""

from dataclasses import dataclass, field
from time import monotonic

from pydantic import ValidationError

from compass_agent.llm.continuation import canonical
from compass_agent.llm.errors import RuntimeFailure
from compass_agent.llm.systemone_decision import validate_answers
from compass_agent.runtime.private_state import digest
from compass_agent.schemas import DecisionInput, DecisionQuestion

PROTECTED = 3
TRIGGER = 8
BATCH = 16
DROP_CONFIDENCE = 0.80


@dataclass
class Selection:
    groups: list
    question: str
    actions: list
    decided: dict[str, bool] = field(default_factory=dict)
    attempts: list = field(default_factory=list)
    reason: str = "below_threshold"
    fingerprint: str = ""
    elapsed: float = 0
    state: dict | None = None
    stopped: bool = False

    @property
    def retained(self):
        # 未判断或失败的轮都进入后续的主帧和摘要候选集合。
        return [g for g in self.groups if not self.decided.get(g.id, False)]

    def _history_key(self):
        return digest([self.question, self.actions, [g.content_hash for g in self.groups]])

    def _background(self, observations):
        return {
            "currentQuestion": self.question,
            "recentTurns": [g.view() for g in self.groups[-PROTECTED:]],
            "currentObservations": observations,
            "candidates": [g.view() for g in self.groups[:-PROTECTED]],
        }

    def snapshot(self):
        return {
            "inputFingerprint": self.fingerprint,
            "historyKey": self._history_key(),
            "observations": self.state["currentObservations"] if self.state else [],
            "protected": [g.id for g in self.groups[-PROTECTED:]],
            "kept": [g.id for g in self.retained],
            "dropped": [k for k, v in self.decided.items() if v],
            "unjudged": [g.id for g in self.groups[:-PROTECTED] if g.id not in self.decided],
            "reason": self.reason,
            "batchAttemptRefs": self.attempts.copy(),
            "elapsedMs": int(self.elapsed * 1000),
        }

    def restore(self, snapshot):
        # 接管时轮号相同也可能发生了来源变更，不能把旧决策移植到另一份原文上。
        if snapshot["historyKey"] != self._history_key():
            from compass_agent.models.errors import ModelError

            raise ModelError("context_access_changed", 403)
        self.fingerprint = snapshot["inputFingerprint"]
        self.state = self._background(snapshot["observations"]) if self.fingerprint else None
        dropped = set(snapshot["dropped"])
        self.decided = {
            g.id: g.id in dropped
            for g in self.groups[:-PROTECTED]
            if g.id not in snapshot["unjudged"]
        }
        self.attempts = list(snapshot["batchAttemptRefs"])
        self.elapsed = snapshot["elapsedMs"] / 1000
        self.reason = snapshot["reason"]
        self.stopped = self.reason not in {"below_threshold", "selected"}

    async def advance(self, calls, *, below=None, observations=()):
        if (
            self.stopped
            or len(self.groups) <= PROTECTED
            or len(self.decided) == len(self.groups) - PROTECTED
        ):
            return
        if below is None and (len(self.groups) < TRIGGER or self.decided):
            return
        start = monotonic()
        deadline = min(start + 8 - self.elapsed, calls.deadline)
        try:
            config = await calls.decision_config()
            if not config:
                self.reason = "unavailable"
                self.stopped = True
                return
            policy, version, limit = config
            if self.state is None:
                # 所有批次共享完整的依赖背景。仅缩小题数，不能截断原始定义或更正。
                self.state = self._background([*self.actions, *observations])
                self.fingerprint = digest(
                    [self.state, version, policy, [g.content_hash for g in self.groups]]
                )
            elif self.fingerprint != digest(
                [self.state, version, policy, [g.content_hash for g in self.groups]]
            ):
                # 接管后若判定模型或提示词已切换，未判组保留，不拼接两套判定标准。
                self.reason = "unavailable"
                self.stopped = True
                return
            pending = [g.id for g in self.groups[:-PROTECTED] if g.id not in self.decided]
            while pending:
                if monotonic() >= deadline:
                    self.reason = "timeout"
                    self.stopped = True
                    break
                request = None
                keys = pending[:BATCH]
                while keys:
                    request = DecisionInput(
                        state=self.state,
                        questions={
                            key: DecisionQuestion(
                                type="choice",
                                instructions={"policy": policy, "groupId": key},
                                criteria={"keep": "保留完整历史轮", "drop": "本次移出完整历史轮"},
                            )
                            for key in keys
                        },
                    )
                    if len(canonical(request.model_dump(mode="json"))) + 32 <= limit:
                        break
                    keys.pop()
                if not keys or request is None:
                    self.reason = "oversized"
                    self.stopped = True
                    break
                result = await calls.decide(request, deadline, self.fingerprint)
                if result.get("attempt"):
                    self.attempts.append(result["attempt"])
                try:
                    answers = validate_answers(request.questions, result.get("answers"))
                except (RuntimeFailure, ValidationError, ValueError):
                    self.reason = result.get("reason") or "invalid_result"
                    self.stopped = True
                    break
                for key, answer in answers.items():
                    self.decided[key] = (
                        answer.choice == "drop"
                        and (answer.probabilities or {}).get("drop", 0) >= DROP_CONFIDENCE
                    )
                pending = pending[len(keys) :]
                self.reason = "selected"
                # 路由前仅做一次选择。拿到实际模型窗口后，每批都复测完整主请求。
                if below is None or below(self.retained):
                    break
        finally:
            self.elapsed += monotonic() - start
