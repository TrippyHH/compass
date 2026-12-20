"""用相同的合成历史、高压窗口和确定性摘要器比较三种保留方式。"""

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from compass_agent.context_runtime.compaction import compact, recent_turns, summary_message
from compass_agent.context_runtime.history import TurnGroup
from compass_agent.goal.anchor import render
from compass_agent.schemas import ChatMessage

GOAL = "月度经营复盘"
RULES = ["仅看华东", "按实付"]
TODO = "核查库存"
FAILURE = "排除旧表"
FACTS = ["销售=120", "营销=25", "转化=8", "库存=92"]
WINDOW = 1600
LIMITS = SimpleNamespace(max_output_tokens=512, context_window_tokens=8192, max_input_tokens=7000)


def units(text):
    # 和个人 L24 相同，用 UTF-8 字节数保守估算 Token 上界，完全离线。
    return len(text.encode("utf-8"))


def prefix(facts):
    goal = SimpleNamespace(
        id=str(UUID(int=25)),
        revision=1,
        rounds_started=len(facts),
        contract={"objective": GOAL, "constraints": RULES, "acceptance": []},
        budget={"maxRounds": 8},
    )
    entries = {}
    for i, (kind, title, status) in enumerate(
        [
            ("todo", TODO, "open"),
            ("failure", FAILURE, "done"),
            *(("conclusion", f, "done") for f in facts),
        ]
    ):
        key = "item" + str(i)
        entries[key] = SimpleNamespace(
            key=key, row=SimpleNamespace(kind=kind, status=status), body={"title": title}
        )
    return render(goal, entries, {"round": 1}, 1, 1)


class Summary:
    def __init__(self):
        self.tokens = 0

    async def summarize(self, request, attempt):
        # 限定输出为最近两个数值及交班约束。目标、账本均不会读取本函数的结果。
        content = request.messages[1].content
        facts = re.findall(r"(?:销售|营销|转化|库存)=\d+", content)
        text = " ".join([*(s for s in [GOAL, *RULES, TODO, FAILURE] if s in content), *facts[-2:]])
        self.tokens += units(str(request.messages)) + units(text)
        return {"attempt": attempt, "text": text}


async def run(name, optimize, with_goal):
    history = []
    seen = []
    summary = None
    calls = Summary()
    tokens = anchor_tokens = repeated = retained = total = complete = 0
    protected = [GOAL, *RULES, TODO, FAILURE]
    for i, fact in enumerate(FACTS):
        text = " ".join([*(protected if i == 0 else []), fact, "核对原始流水。" * 48])
        history.append(
            TurnGroup(str(i), UUID(int=i + 1), i + 1, (ChatMessage(role="user", content=text),))
        )
        seen.append(fact)
        fixed = prefix(seen) if with_goal else ""
        handover = ""
        if optimize:
            summary = await compact(
                calls,
                history,
                question=GOAL,
                policy="提取本阶段交班要点",
                limits=LIMITS,
                capacity=4096,
                previous=summary,
            )
            assert summary
            handover = summary_message(summary).content
        tail = recent_turns(history, {g.id for g in history}, WINDOW - units(fixed + handover))
        frame = fixed + handover + "".join(g.messages[0].content for g in tail)
        assert units(frame) <= WINDOW
        if with_goal:
            assert all(s in frame for s in protected)
        hits = sum(f in frame for f in seen)
        retained += hits
        total += len(seen)
        # 固定执行器对每个找不到的数值重查一次。缺少业务约束则本阶段不能交付。
        repeated += len(seen) - hits
        complete += int(all(s in frame for s in protected))
        tokens += units(frame)
        anchor_tokens += units(fixed)
    return [
        name,
        f"{complete}/{len(FACTS)}",
        f"{retained}/{total}",
        repeated,
        tokens + calls.tokens,
        anchor_tokens,
    ]


async def main():
    rows = [
        await run("滑动窗口", False, False),
        await run("阶段摘要", True, False),
        await run("目标与账本", True, True),
    ]
    report = Path(__file__).resolve().parents[3] / "work" / "lesson25" / "comparison.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 月度经营分析 · 离线对比",
        "",
        "四阶段合成数据，固定窗口 1600 字节。Token 按 UTF-8 字节上界估算，包含摘要开销。",
        "",
        "| 策略 | 阶段完成率 | 关键事实保留 | 重复查询 | 估算 Token 上界 | 其中锚点 |",
        "|---|---:|---:|---:|---:|---:|",
        *("| " + " | ".join(map(str, row)) + " |" for row in rows),
        "",
        "每次缺少已查数值就模拟补查一次。阶段完成要求目标、两项约束、待办和失败记录全部可见。",
        "使用固定摘要规则。数据仅用于复现保留机制，无法推断真实模型的正确率或计费。",
    ]
    report.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    print(json.dumps(rows, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
