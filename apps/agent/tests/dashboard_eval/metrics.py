"""评分只读最初的零售事实，不以生产校验器的通过标志替代业务判断。"""

import math
import re

ANCHOR = re.compile(r"\[\[([\w.-]+):(-?\d+(?:\.\d+)?)(%?)\]\]")


def close(value, expected):
    return type(value) in (int, float) and math.isclose(value, expected, abs_tol=1e-6)


def grade(rows, bundle, *, category="channels"):
    spec = bundle["spec"]
    cards = {item["id"]: item for item in spec["cards"]}
    total = sum(row["gmv"] for row in rows)
    # 汇总分子、分母后再相除，防止分渠道毛利率的算术均值混过检查。
    expected = {
        "sales": total,
        "margin": sum(row["gross_profit"] for row in rows) / total,
        "mix": total,
    }
    parts = {row["channel"]: row["gmv"] for row in rows}
    series = cards.get("mix", {}).get("series", [])
    dist = {point["label"]: point for point in series}
    shape = (
        spec.get("category") == category
        and len(cards) == len(spec["cards"])
        and cards.get("sales", {}).get("type") == "kpi_card"
        and cards.get("margin", {}).get("type") == "kpi_card"
        and cards.get("mix", {}).get("type") == "stacked_composition"
        and len(series) == len(parts)
        and dist.keys() == parts.keys()
    )
    identity = (
        shape
        and all(close(cards[key].get("value"), value) for key, value in expected.items())
        and all(close(dist[name].get("value"), amount) for name, amount in parts.items())
    )
    distribution = (
        shape
        and all(
            close(dist[name].get("share"), amount * 100 / total) for name, amount in parts.items()
        )
        and abs(sum(point["share"] for point in series) - 100) <= 0.1
    )
    # 报告与卡片同时写错时，两者互相比对仍然相等，因此要回到源数据。
    for key, card in cards.items():
        if card["metric"] == "net_roi":
            expected[key] = sum(r["net_profit"] for r in rows) / sum(r["ad_spend"] for r in rows)
        elif card["type"] == "dual_axis_combo" and card["metric"] == "gmv":
            expected[key] = total
    anchors = ANCHOR.findall(bundle["report"])
    matches = sum(
        key in expected and close(float(token) / (100 if percent else 1), expected[key])
        for key, token, percent in anchors
    )
    anchored = {"sales", "margin", "mix"} <= {a[0] for a in anchors} and matches == len(anchors)
    return {
        "identity": identity,
        "distribution": distribution,
        "anchors": (matches, len(anchors)),
        "anchored": anchored,
        "legal": identity and distribution and anchored,
    }


def applied(rows, bundle):
    """新配方的三个观察点均来自产物，不能仅检查版本号或规则开关。"""
    cards = bundle["spec"]["cards"]
    # 测试渠道在独立样本表中固定排第三，不复用被测过滤器的关键词判别。
    retail = rows[:2]
    roi = sum(row["net_profit"] for row in retail) / sum(row["ad_spend"] for row in retail)
    return {
        "net_roi": any(
            card["type"] == "kpi_card"
            and card["metric"] == "net_roi"
            and close(card.get("value"), roi)
            for card in cards
        ),
        "dual_axis": any(
            card["type"] == "dual_axis_combo"
            and card.get("axis") == "dual"
            and card.get("metric") == "gmv"
            and card.get("secondary") == "net_roi"
            and len(card["series"]) == len(retail)
            and {p["label"] for p in card["series"]} == {r["channel"] for r in retail}
            and all(
                close(p.get("value"), r["gmv"])
                and close(p.get("secondary"), r["net_profit"] / r["ad_spend"])
                for p in card["series"]
                for r in retail
                if p["label"] == r["channel"]
            )
            for card in cards
        ),
        "exclude_test": (
            bundle["datasets"]["retail"] == retail and grade(retail, bundle)["identity"]
        ),
    }


def corrected(first, repeat):
    missed = [key for key, ok in first.items() if not ok]
    # 没有首轮缺陷便没有可观察的纠正机会，禁止空集按 100% 计。
    if not missed or not repeat:
        raise ValueError("缺少可比较的首轮缺陷或换期样本")
    return sum(row[key] for row in repeat for key in missed), len(missed) * len(repeat)
