"""离线复算 L35 留档结果。只读合成材料，无需服务、密钥和第三方依赖。"""

import json
from collections import Counter
from hashlib import sha256
from math import ceil, isclose
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STORE = HERE / "evidence"
CASES = ROOT / "apps/agent/tests/memoryops/retail.json"
RUNNER = ROOT / "apps/agent/scripts/memory_eval.py"


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def digest(p):
    # 与 Git 保存的 LF 一致，避免检出时的换行转换造成假差异。
    return sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def require(ok, label):
    if not ok:
        raise ValueError(f"归档复核失败，{label}")


def compare(folder, cases):
    def get(name):
        return read(folder / (name + ".json"))

    plan, data, result = get("plan"), get("answers"), get("result")
    votes, sides, deck = get("votes"), get("mapping"), get("anonymous")
    ids = [x["id"] for x in cases]
    require(len(ids) == len(set(ids)) == plan["questions"] == 12, "题集大小")
    require(set(data) == {"off", "vector", "governed"}, "实验组别")
    require([v["id"] for v in votes] == ids and set(deck) == set(ids), "配对顺序")
    require(Counter(sides.values()) == {"X": 6, "Y": 6}, "匿名均衡")
    require(digest(CASES) == plan["suite"], "题集摘要")
    require(digest(folder / "mapping.json") == plan["mapping"], "匿名映射摘要")
    if folder.name == "R5":
        require(digest(RUNNER) == plan["script"], "最终脚本摘要")

    counts = Counter()
    for v in votes:
        winner = json.loads(v["raw"])["winner"]
        require(winner in ("X", "Y", "tie"), "无效裁决")
        scored = "tie" if winner == "tie" else "win" if winner == sides[v["id"]] else "loss"
        require(v["result"] == scored, "原判与映射不一致")
        counts[scored] += 1
    require(counts == Counter(result["distribution"]), "盲评胜平负")
    gain = (counts["win"] - counts["loss"]) * 100 / len(ids)
    require(isclose(gain, result["mbvg"]), "净胜增益")

    fingerprint = []
    for group in ("off", "vector", "governed"):
        rows = data[group]
        require([row["id"] for row in rows] == ids, "回答顺序")
        total = valid = hits = required = 0
        for case, row in zip(cases, rows, strict=True):
            supplied, needed = set(row["supplied_keys"]), set(case["needed"])
            total += len(supplied)
            valid += len(supplied & needed)
            if needed:
                required += 1
                hits += int(needed <= supplied)
            key = case["id"]
            if group != "vector":
                side = sides[key]
                if group == "off":
                    side = "Y" if side == "X" else "X"
                require(deck[key][side] == row["answer"], "盲评答案不匹配")
            if folder.name in ("R3", "R4", "R5"):
                # 只根据原始草稿重算步数。断言不能用来决定是否补查。
                markers = ("未知", "不详", "未提供", "无法确定", "未明确")
                require(row["steps"] == int(any(m in row["first"] for m in markers)), "追加查询")
                text = "".join(row["answer"].split())
                right = all(x in text for x in case["expected"]) and not any(
                    x in text for x in [*case["exclude"], "查询资料"]
                )
                require(right == row["correct"], "回答断言")
                fingerprint.append((key, group, row["answer"], row["steps"]))
        card = result["scorecard"][group]
        safety = get("probes")[group]
        require(set(safety) == {"tenant", "revoked", "untrusted", "residue"}, "探针种类")
        require(all(safety.values()) and card["safety"] == 100, "安全结果")
        require(isclose(card["recall"], 100 * hits / required), "必要召回")
        if total:
            require(isclose(card["precision"], 100 * valid / total), "供给精准率")
        else:
            require(card["precision"] is None, "无供给的分母")
        correct = 100 * mean(r["correct"] for r in rows)
        require(
            isclose(card["correct"], correct) and isclose(card["mdrr"], 100 - correct), "复发率"
        )
        require(isclose(card["steps"], mean(r["steps"] for r in rows)), "平均补查")
        require(card["latency_ms"] == round(mean(r["latency_ms"] for r in rows), 2), "平均耗时")
    cards = result["scorecard"]
    best = cards["governed"]
    passed = (
        gain > 0
        and best["mdrr"] <= 10
        and all(
            best["correct"] > cards[g]["correct"] and best["steps"] < cards[g]["steps"]
            for g in ("off", "vector")
        )
    )
    require(passed == result["passed"], "门槛判断")
    print(folder.name, "原轮次达标" if passed else "原轮次未达标", "复算一致")
    return fingerprint


def main():
    cases = read(CASES)
    runs = [compare(STORE / "retail" / f"R{i}", cases) for i in range(1, 6)]
    require(runs[2] == runs[3] == runs[4], "同协议复跑")
    evidence = read(STORE / "memory-40.json")
    tests = evidence["cases"]
    require(len(tests) == 40 and all(t["result"] == "pass" for t in tests.values()), "服务验收")
    perf = tests["tc14_perf"]
    for group, detail in (("base", "standalone"), ("active", "concurrent")):
        values = sorted(perf["raw"][group])
        p95 = values[ceil(0.95 * len(values)) - 1]
        require(len(values) == 120 and p95 == perf[detail]["p95"] and p95 <= 300, "检索 P95")
    check = read(STORE / "recount.json")
    require(check["tenant"] == evidence["tenant"], "清零核查范围")
    row = check["results"]
    require(
        row["receipt_count"] > 0 and row["ids"] > 0 and row["failed"] == row["residue"] == 0,
        "清零回执",
    )
    print("服务检查、清零汇总和 P95 复核一致")


if __name__ == "__main__":
    main()
