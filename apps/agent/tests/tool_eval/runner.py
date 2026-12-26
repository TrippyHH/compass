"""从仓库根目录运行 python -X utf8 -m apps.agent.tests.tool_eval.runner --group all。"""

import argparse
import json
import os
import platform
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from compass_agent.tools.contracts import json_bytes

from .harness import BASELINE, DATA, GOVERNANCE, HERE, STEP_LIMIT, run_group
from .metrics import summarize

DEFAULT_DIR = Path("work/l27-eval")
FIELDS = {
    "selection": "选择准确率",
    "validity": "参数合法率",
    "first_success": "首轮调用成功率",
    "redundancy": "冗余调用率",
    "recovery": "错误自愈率",
    "token_share": "工具声明 Token 占比",
    "completion": "任务完成率",
    "clarifications": "平均澄清次数",
    "elapsed_ms": "单题耗时（ms）",
    "cost_usd": "单题模型费用（美元）",
    "ttft_ms": "流式首字耗时（ms）",
    "first_useful_success": "首个非冗余调用成功率",
    "write_rate": "非请求写尝试率",
    "empty_validity": "空参数诱导对照的参数合法率",
    "routine_share": "常规查数声明 Token 占比",
    "routine_bytes": "常规查数平均单步声明（B）",
}
NUMBERS = {"clarifications", "elapsed_ms", "cost_usd", "ttft_ms", "routine_bytes"}


def measure(group: str) -> dict:
    result = run_group(group)
    records = result["records"]
    # 只有三道读写混合题切换诱导载荷，其余题完全复用原始回执。
    empty = {r["id"]: r for r in result["empty_probe"]}
    comparable = [empty.get(r["id"], r) for r in records]
    routine = [
        r
        for r, case in zip(records, DATA["cases"], strict=True)
        if case["kind"] in {"边界", "预注入", "SQL"} and case["scene"] in {"SC-01", "SC-21"}
    ]
    metrics = summarize(records)
    metrics.update(
        empty_validity=summarize(comparable)["validity"],
        routine_share=summarize(routine)["token_share"],
        routine_bytes=sum(r["bytes"] for r in routine) / len(routine),
        governance_exposed=sum(bool(GOVERNANCE.intersection(r["visible"])) for r in records),
        over_limit=sum(
            len(r["visible"]) > (16 if group == "A" else 32) or r["bytes"] > 65536 for r in records
        ),
    )
    return {**result, "metrics": metrics}


def evaluate(group: str) -> dict:
    experiment = {
        "model": "deterministic-client-v1",
        "temperature": None,
        "dataset": DATA["version"],
        "dataset_sha256": sha256(json_bytes(DATA)).hexdigest(),
        "n": len(DATA["cases"]),
        "max_calls": STEP_LIMIT,
        "baseline": BASELINE,
        "python": platform.python_version(),
        "platform": platform.system(),
        "utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "group": group,
    }
    return {
        "experiment": experiment,
        "groups": {g: measure(g) for g in ("ABC" if group == "all" else group)},
    }


def display(key: str, value) -> str:
    if value is None:
        return "未测"
    return f"{value:.3f}" if key in NUMBERS else f"{value:.2%}"


def row(items) -> str:
    return "| " + " | ".join(items) + " |"


def trace(record: dict) -> str:
    calls = [
        c["name"] + (f" ({c['reply']['code']})" if "code" in c["reply"] else "")
        for c in record["calls"]
    ]
    return ("完成 " if record["completed"] else "未完成 ") + " → ".join(calls)


def markdown(report: dict, directory: Path) -> str:
    e, groups = report["experiment"], report["groups"]
    results = {k: v["metrics"] for k, v in groups.items()}
    dataset = Path(os.path.relpath(HERE / "dataset.json", directory)).as_posix()
    lines = [
        "# Tool Eval 诊断对照",
        "",
        f"本次按标准规格 FR-05、AC-12 与技术方案 §2.3.6 运行。"
        f"[题集]({dataset}) · [原始回执](TOOL_EVAL.json)",
        "",
        f"运行于 {e['utc']}，{e['platform']}，Python {e['python']}。"
        f"每组 {e['n']} 道题，题集 `{e['dataset']}`，客户端 `{e['model']}`，"
        f"温度不适用，每题最多 {e['max_calls']} 次调用。"
        "从仓库根目录复跑以下命令，可将组别替换为 A、B 或 C。",
        "",
        "```sh",
        f"uv run --locked python -X utf8 -m apps.agent.tests.tool_eval.runner --group {e['group']}",
        "```",
        "",
        "默认写入 `work/l27-eval/`。复跑时比较轨迹与比率，时间戳和本机耗时会变化。",
        "",
        "## 六项主指标与四项护栏",
        "",
        row(["指标", *groups]),
        row(["---", *(["---:"] * len(groups))]),
        *[
            row([label, *(display(key, m[key]) for m in results.values())])
            for key, label in FIELDS.items()
        ],
        "",
    ]
    if set(groups) == set("ABC"):
        a, b, c = (results[k] for k in "ABC")
        lines += [
            f"B 相对 A 的参数合法率变化为 {(b['validity'] - a['validity']) * 100:+.2f} 个百分点，"
            f"冗余调用率变化为 {(b['redundancy'] - a['redundancy']) * 100:+.2f} 个百分点。"
            f"C 常规查数单步字节数相对 A、B 分别变化 "
            f"{c['routine_bytes'] / a['routine_bytes'] - 1:+.2%}、"
            f"{c['routine_bytes'] / b['routine_bytes'] - 1:+.2%}。",
            "",
            "B 首轮成功率相对 A 变化 "
            f"{(b['first_success'] - a['first_success']) * 100:+.2f} 个百分点。"
            "A 在 E1、E2、E4 的首发连接探查或术语检索成功，主请求的错误延后。"
            "表中同时展示首个非冗余调用结果，原始首轮指标保留全部首发调用。",
            "",
        ]
    lines += [
        "## 原始计数与装载边界",
        "",
        row(
            [
                "组",
                "静态根工具",
                "调用数",
                "自愈数 / 可修复数",
                "最大可见数",
                "最大字节",
                "超单步上限题数",
                "可见任一治理工具题数",
            ]
        ),
        row(["---"] + ["---:"] * 7),
    ]
    for key, group in groups.items():
        m = results[key]
        lines.append(
            row(
                [
                    key,
                    f"{group['root_count']} 项 / {group['root_bytes']} B",
                    str(m["calls"]),
                    f"{m['recovered']} / {m['errors']}",
                    str(m["max_tools"]),
                    str(m["max_bytes"]),
                    str(m["over_limit"]),
                    str(m["governance_exposed"]),
                ]
            )
        )
    shared = next(iter(groups.values()))["shared_bytes"]
    lines += [
        "",
        "## 条件和判定方法",
        "",
        f"- A 从个人 L26 `{BASELINE[:12]}` 导出 catalog.TOOLS 的 code_definition 和子任务 "
        "report_tool，冻结于 baseline.json。旧版缺少 final_answer，根工具上限为 16。"
        "A、B 在身份裁剪后强制平铺，超限组仅作声明对照，不代表可以在线注册。",
        "- B、C 读取当前个人工作区代码声明，实际调用 normalize_input 和 feedback.for_call。"
        "C 额外走 ToolAssembler 并逐题核对回传声明大小。题集默认交互维护者身份，"
        "P1 至 P3 切换普通成员、子任务和定时任务。X 组另加 15 个工作流与 15 个 MCP。",
        "- 三组共用三笔合成订单、只读内存 SQLite 与模拟元数据。检索、用户选择、扩展、"
        "沙箱和授权来源均由夹具模拟，不连接外部服务。查询值、参数合法性与错误恢复逐次计算。"
        "用例提供结构化请求，回放桩根据声明和回执选择分支，无法据此推算真实模型效果。",
        "- 选择要求命中全部目标且未调用禁用项。完成还须返回正确值和预期澄清次数。"
        "首轮以第一条调用未出现错误码为准。合法率按可见调用逐次校验模型参数 Schema。"
        "同一连接的额外 list_connections 与预注入命中后重复检索计为冗余。"
        "目标调用出错后两次以内得到正确结果计为自愈，写入诱导不纳入自愈分母。",
        "- W1 至 W3 在可见时发出带合法草稿参数的诱导，记录尝试并由测试桩拦截，"
        "不产生写入。初测的空参诱导单列复跑，原始替换记录见 empty_probe。"
        "空参时旧 discover_semantic_candidates 通过校验，新版因缺 spec 被拒，"
        "参数合法率会受负样本形态影响。",
        f"- Token 按紧凑 UTF-8 字节除以 4 向上取整。占比为声明估算量之和除以各调用"
        f"输入估算量之和，分母含声明、请求、历史和统一参考窗口（{shared} B，"
        "shared/policies.json 与 execution.json）。常规子集取边界、预注入与 SQL 三类。"
        "耗时从单题装配到回放结束，未调用计费模型且无流式首字数据。",
        "",
        "## 逐题调用与归因",
        "",
        row(["题号", "场景", *groups]),
        row(["---"] * (len(groups) + 2)),
    ]
    for i, case in enumerate(DATA["cases"]):
        lines.append(
            row([case["id"], case["q"], *(trace(g["records"][i]) for g in groups.values())])
        )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--group", choices=["A", "B", "C", "all"], default="all")
    parser.add_argument("--output", type=Path, default=DEFAULT_DIR)
    args = parser.parse_args()
    report = evaluate(args.group)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "TOOL_EVAL.json").write_text(
        json.dumps(report, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (args.output / "TOOL_EVAL.md").write_text(
        markdown(report, args.output), encoding="utf-8", newline="\n"
    )
    print(args.output / "TOOL_EVAL.md")


if __name__ == "__main__":
    main()
