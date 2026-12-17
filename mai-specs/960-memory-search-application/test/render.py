"""Render both readable editions from the published, sanitized paired matrix."""

import json
import sys
from pathlib import Path

from probe_metrics import replay_rank, summarize_probes
from statistics960 import ARMS, summarize

ROOT = Path(__file__).resolve().parent


def fmt(value, pattern=".1f", suffix=""):
    return "—" if value is None else f"{value:{pattern}}{suffix}"


def fraction(value):
    return f"{value['hit']}/{value['n']}" if value["n"] else "—"


def markdown(data):
    summary = data["summary"]
    groups = summary["groups"]
    pair = summary["pairs"]["NC-OC"]
    lines = [
        "# 第 34 课 · 记忆搜索优化，能多答对几道题？",
        "",
        "## 先想清楚要比较什么",
        "",
        "先判断模型是否在需要时搜索，再核对它有没有找齐有效约定。把必需背景直接给它，"
        "可以观察应用问题。最后回到用户，比较首次回答的完整性、耗时和生成费用。",
        "",
        "## 题目从哪里来",
        "",
        "当前 Retail 合成业务库覆盖七大区域，核对 9,446 笔带符号分录。管理员预置 100 "
        "条可见记忆，另验两条旧版与两条隔离记录。12 道回归题、9 道新题计入主分。另有 9 "
        "道变体只看应用。",
        "",
        "| 编号 | 任务 | 应查记忆 | 需查账 | 验收点 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key, case in (data["cases"] | data["controls"]).items():
        trigger = {True: "应查", False: "无需查", None: "可选"}[case["trigger"]]
        lines.append(
            f"| {key} | {case['title']} | {trigger} | {'是' if case['ledger'] else '否'} | "
            f"{case['expected']} |"
        )
    lines += [
        "",
        "## 怎么打分",
        "",
        "每版各 93 次提交，模型 gpt-6.1-sol。A 关闭记忆，B 仅预加载，C 开放实际搜索与详情，D "
        "直接给齐适用约定。A 至 D 每题独立会话，每组一次。D 另跑 9 道变体。"
        "正式对照使用验收后新建的运行记录。",
        "",
        "总分为 100 × 首轮完整完成数 ÷ 21。既核对答案，也核对取数和明确要求的无记录核查。"
        "保留澄清、未交付和服务故障。冲突题按是否列明差异并准确请求确认打分。",
        "",
        "## 总体结果",
        "",
        f"**{data['conclusion']['title']}**",
        "",
        data["conclusion"]["body"],
        "",
        "| 组别 | 通过 | 百分制 | 执行 P50 秒 | 执行 P95 秒 | 已计生成美元 | 每完成一题美元 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm in ARMS:
        v = groups[arm]
        cost = v["cost"]
        lines.append(
            f"| {'新版' if arm[0] == 'N' else '旧版'} {arm[1]} | {v['passed']}/{v['n']} | "
            f"{fmt(v['score'])} "
            f"| {fmt(v['execution']['p50'])} | {fmt(v['execution']['p95'])} | "
            f"{fmt(cost['knownUsd'], '.3f')} | {fmt(cost['perPassUsd'], '.3f')} |"
        )
    lines += [
        "",
        f"完整配置新增完成 {pair['wins']} 道，退步 {pair['losses']} 道，都通过 {pair['both']} "
        f"道，都未通过 {pair['neither']} 道。配对分差为 {pair['delta']:+.1f} 分，按意图重抽样的 "
        f"95% 区间为 {pair['ci95'][0]:+.1f} 到 {pair['ci95'][1]:+.1f} 分。",
        "",
        "新版 C 对比仅预加载的新版 B，新增完成 12 题、退步 3 题，净增 9 题。"
        "其中 4 题要求实际搜索，B 组无法执行。单看另外 17 题，新版 B 通过 7 题，C 通过 12 题。",
        "",
        "新版 C 相对旧版 C 的两次退步都发生在运行环节。仅看双方正常结束的 19 题，各通过 16 题。",
        "",
        "## 四层诊断",
        "",
        "给齐所需背景的 10 道主任务，两版 D 均通过 10 道。9 道受控变体两版均通过 8 道。"
        "两版均在历史假设题执行中断。实际对话中，两版 C 都找齐了 8 道应查正例中的 7 道。",
        "",
    ]
    for name, key in (("旧版", "OC"), ("新版", "NC")):
        arm = groups[key]
        trig, app = arm["trigger"], arm["application"]
        control = summary["controls"][key[0] + "D"]
        lines.extend(
            [
                f"- {name} C 首步同时有搜索和详情 {fraction(trig['availability'])}，应查触发 "
                f"{fraction(trig['recall'])}，误查 {fraction(trig['falseRate'])}，"
                f"搜索实际使用向量 {fraction(arm['vector']['used'])}。给齐后完整完成 "
                f"{fraction(app['afterCoverage'])}，D 组额外变体通过 "
                f"{control['passed']}/{control['n']}。"
            ]
        )
    lines += [
        "",
        "| 可见条数 | 版本 | 固定检索方式 | 前五找齐 | 召回率@5 | 精确率@5 | MRR@5 | nDCG@5 |",
        "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in data["panels"]:
        q = r["at"]["5"]
        mode = {"lexical": "词法与标签", "online": "在线向量", "cached": "预计算向量"}[r["mode"]]
        lines.append(
            f"| {r['size']} | {'旧版' if r['version'] == 'O' else '新版'} | {mode} | "
            f"{q['found']}/{r['n']} | {q['recall']:.1%} | {q['precision']:.1%} | {q['rr']:.3f} "
            f"| {q['ndcg']:.3f} |"
        )
    lines += [
        "",
        "10 条规模的原始 12 条查询因解析错误缺失。表中该档为单独的 5 条留出查询，原查询未重跑。"
        "1,000 条规模新版有一次服务失败，计为未找齐。完整标签加权在留出查询上仍是 5/5，"
        "保留原排序。",
        "",
        data["conclusion"]["example"],
        "",
        "## 时间、成本与解释边界",
        "",
        f"执行用时配对中位差为 {fmt(pair['medianDelta'], '+.1f')} 秒，更快 {pair['faster']} 题，"
        f"更慢 {pair['slower']} 题。生成总费用变化 {fmt(pair['costDeltaPct'], '+.1f', '%')}。"
        "成本含失败任务的已计费生成调用，向量与基础设施费用未知。",
        "",
        "同机服务有负载波动，初期发生执行异常，后续各组降低在途任务数。"
        "每个版本每组只有一次观测。更详细的配对、遗漏和工具耗时见 HTML 版。",
        "",
        data["conclusion"]["cost"],
        "",
        data["conclusion"]["scope"],
        "",
        data["conclusion"]["advice"],
        "",
        "## 新版完整配置逐题复核",
        "",
    ]
    for k, c in data["cases"].items():
        r = data["rows"]["NC" + k]
        lines += [f"- **{k} {c['title']} · {r['outcome']}**　{r['note']}"]
    return "\n".join(lines) + "\n"


def render(data, target):
    data["summary"] = summarize(data)
    data["panels"] = summarize_probes(data["probes"])
    data["rank"] = replay_rank(data["probes"])
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    target.mkdir(parents=True, exist_ok=True)
    (target / "retail-960-paired.json").write_text(payload + "\n")
    template = (ROOT / "report.template.html").read_text()
    # Bundle the already pinned browser distribution so the HTML also works offline.
    chart_lib = (
        ROOT.parents[2]
        / "node_modules/.pnpm/echarts@6.1.0/node_modules/echarts/dist/echarts.min.js"
    )
    library = chart_lib.read_text()
    if "</script" in library.lower():
        raise ValueError("Unexpected closing script tag in chart library")
    # The download retains scores and all channel ranks. The reader only needs the order.
    display = data | {
        "probes": [
            {**q, "candidates": [{"id": c["id"]} for c in q["candidates"]]}
            for q in data["probes"]
            if q["version"] == "N" and q["mode"] == "online"
        ]
    }
    readable = json.dumps(display, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    html = (
        template.replace("/*REPORT_CSS*/", (ROOT / "report.css").read_text())
        .replace(
            '<script src="./echarts-6.1.0.min.js"></script>', "<script>" + library + "</script>"
        )
        .replace("/*REPORT_JS*/", (ROOT / "report.js").read_text())
        .replace("/*REPORT_DATA*/", readable.replace("<", "\\u003c"))
    )
    (target / "EVAL_REPORT.html").write_text(html)
    (target / "EVAL_REPORT.md").write_text(markdown(data))


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "retail-960-paired.json"
    render(json.loads(src.read_text()), Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT)
