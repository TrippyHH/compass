"""L24 离线实例。每个进程只加载一个提交，标准输入输出各一行代表一次独立实验。"""

import asyncio
import json
import re
import sys
from functools import cache
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from time import perf_counter_ns
from types import SimpleNamespace as NS
from unittest.mock import patch
from uuid import UUID

import httpx
from compass_agent.context_runtime.history import TurnGroup
from compass_agent.schemas import ChatMessage, DecisionAnswer, GenerateInput, ModelTokenLimits

ROOT = Path.cwd() / "apps/agent/src/compass_agent"
# 两个提交的入口与调用协议不同，按当前子进程的包路径动态加载。
selection = import_module("compass_agent.context_runtime.selection")
optimizer = import_module("compass_agent.context_runtime.optimizer")
compaction = import_module("compass_agent.context_runtime.compaction")
if any(
    Path(m.__file__ or "").resolve().parent != ROOT / "context_runtime"
    for m in (optimizer, selection, compaction)
):
    raise RuntimeError("实例误用了工作区的可编辑安装")


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


@cache
def prompt(path):
    return (ROOT / "prompts" / path).read_text(encoding="utf-8").strip()


class Replay:
    """只替换外部判定和摘要回包。真实选择器决定要询问哪些组、何时停止。"""

    def __init__(self, case):
        self.case = case
        self.batches = []
        self.summaries = []
        self.receipts = {}
        self.budget = None
        self.deadline = float("inf")
        self.phase = "before_route"

    async def decision_config(self):
        return prompt("support/context/selection.md"), 1, self.case["jev"]

    async def decide(self, request, *_):
        data = request.model_dump(mode="json")
        state, questions = data["state"], data["questions"]
        # 沿用 SystemOne 的三个字段和 httpx 编码器，仅构造请求，不发送。
        body = httpx.Request(
            "POST",
            "https://replay.invalid/systemone",
            json={"model": "jev-replay", "state": state, "questions": questions},
        ).content
        policy = prompt("support/context/selection.md")
        self.batches.append(
            {
                "phase": self.phase,
                "ids": list(questions),
                "candidates": [g["groupId"] for g in state["candidates"]],
                "state": sha256(wire(state)).hexdigest()[:16],
                "bytes": len(body),
                "policies": body.count(wire(policy)[1:-1]),
            }
        )
        answers = {}
        for key in questions:
            drop = key in self.case["drop"]
            answers[key] = dict(
                type="choice",
                choice="drop" if drop else "keep",
                probabilities={"keep": 0.01 if drop else 0.99, "drop": 0.99 if drop else 0.01},
            )
        if self.case.get("missing"):
            answers.popitem()
        return {"answers": answers, "attempt": str(len(self.batches))}

    async def summarize(self, request, *_):
        # 只抽取本次实际收到的凭证行，若前一段已有凭证则随交接传递。禁止从答案键补事实。
        payload = json.loads(request.messages[-1].content)
        text = wire(payload).decode()
        facts = re.findall(r"银行回执 B-06｜[^。]+。差额[^。]+。|口径凭证[^。]+。", text)
        self.summaries.append(len(wire(request.model_dump(mode="json", exclude_none=True))))
        return {
            "text": "".join(dict.fromkeys(facts)) or "待核对",
            "attempt": str(len(self.summaries)),
        }

    async def reply(self, journal, *_, request, **kwargs):
        # 老师版调用边界使用对象，个人版使用字典。两个适配器消费同一份回放规则。
        journal.last_attempt = UUID(int=1 + len(self.batches) + len(self.summaries))
        if request.kind == "decision":
            result = await self.decide(request)
            answers = {k: DecisionAnswer(**v) for k, v in result["answers"].items()}
            return NS(status="completed", answers=answers, error_code=None)
        result = await self.summarize(request)
        return NS(status="completed", finish_reason="stop", text=result["text"])


async def run(case):
    groups = [
        TurnGroup(
            id=str(i),
            run_id=UUID(int=i),
            ordinal=i,
            messages=(
                ChatMessage(role="user", content=body),
                ChatMessage(role="assistant", content="收到"),
            ),
            ranges=(f"{i}/user", f"{i}/answer"),
        )
        for i, body in enumerate(case["history"], 1)
    ]
    question = case["question"]
    request = GenerateInput(
        messages=[
            ChatMessage(role="system", content="仅根据交接记录作答。"),
            ChatMessage(role="user", content=question),
        ],
        max_tokens=512,
    )
    limits = ModelTokenLimits(max_input_tokens=case["main"] + 32, max_output_tokens=512)
    calls = Replay(case)
    journal = NS(run_id=UUID(int=99), prompt=prompt, history_groups=groups, prior_actions=[])
    if sys.argv[1] == "B":
        provider = UUID(int=100)
        journal.user_question = question
        journal.context_binding = {"generation": 1}
        journal.context_accounted_attempts = set()
        journal.prefetch_prompts = lambda *_: None
        journal.store = NS(source_settings=NS(compass_routing_jev_provider_id=provider))
        profile = NS(
            provider_id=provider, binding_version=1, input_tokens=case["jev"], output_tokens=512
        )
        models = NS(repository=NS(get=lambda _: profile))
        args = (models, None, NS(deadline_at=float("inf")), NS(profiles=[profile]))
        engine = optimizer.ContextOptimizer(journal)
        engine.groups = groups
        frame = {
            "input": {"request": request.model_dump(mode="json")},
            "receipt": {"budget": {}, "stepKey": "root"},
        }
        # B 的两个模块分别导入了调用函数。每道题结束后恢复绑定，避免跨题复用。
        with (
            patch.object(selection, "auxiliary_call", calls.reply),
            patch.object(compaction, "auxiliary_call", calls.reply),
        ):
            start = perf_counter_ns()
            await engine.before_route(*args, question)
            calls.phase = "optimize"
            result = await engine.optimize(frame, *args, profile, limits, request)
            elapsed = perf_counter_ns() - start
        info = result["contextOptimization"]
        messages = result["input"]["request"]["messages"]
    else:
        from compass_agent.context_runtime.contracts import DraftFrame

        engine = optimizer.Optimizer(journal, None, None, None, None, question)
        engine.calls = calls
        draft = DraftFrame(request, 1, 0, 0, case["main"])
        start = perf_counter_ns()
        await engine.before_route()
        calls.phase = "optimize"
        result = await engine.optimize(draft, None, limits, None)
        elapsed = perf_counter_ns() - start
        info = result.receipt
        messages = result.request.model_dump(mode="json")["messages"]

    # 只让裁判看到主帧及可观测请求。两版均移除空字段，避免空值序列化差异影响比较。
    visible = [{k: v for k, v in msg.items() if v is not None} for msg in messages]
    return dict(
        elapsed_us=round(elapsed / 1000),
        batches=calls.batches,
        summaries=calls.summaries,
        messages=visible,
        dropped=sorted(info["selection"]["dropped"], key=int),
        pending=info["selection"]["unjudged"],
        estimate=info["measuredUsage"]["after"],
        compacted=bool(info["summary"]),
        tail=info["tailGroupIds"] if info["summary"] else [],
    )


async def main():
    for line in sys.stdin:
        print(json.dumps(await run(json.loads(line)), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
