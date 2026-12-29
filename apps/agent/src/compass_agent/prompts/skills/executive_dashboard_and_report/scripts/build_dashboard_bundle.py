"""只依赖标准库，输入来自当前 Run 的授权聚合行。"""

import math
import re
from collections import defaultdict
from datetime import date, timedelta

RATIOS = {
    "net_roi": ("net_profit", "ad_spend"),
    "gross_margin": ("gross_profit", "gmv"),
    "refund_rate": ("refunds", "orders"),
    "complaint_rate": ("complaints", "orders"),
    "stockout_rate": ("stockouts", "items"),
}
NEGATIVE = {"refund_rate", "return_rate", "complaint_rate", "stockout_rate", "missing_rate"}


def total(rows, metric):
    # 比率必须先合计再相除。分母为零时不展示虚构的增长率。
    if metric in RATIOS:
        num, den = RATIOS[metric]
        divisor = total(rows, den)
        return total(rows, num) / divisor if divisor else 0
    return math.fsum(float(row.get(metric) or 0) for row in rows)


def points(rows, card, dates):
    buckets = defaultdict(list)
    axis = card["dimension"]
    for row in rows:
        buckets[str(row.get(axis) or "未分类")].append(row)
    labels = dates if dates and axis == "date" else sorted(buckets)
    result = []
    for label in labels:
        group = buckets[label]
        value = total(group, card["metric"])
        point = {"label": label, "value": value}
        if card.get("secondary"):
            point["secondary"] = total(group, card["secondary"])
        if card["type"] == "stacked_composition":
            point["share"] = 100 * value / card["value"] if card["value"] else 0
        result.append(point)
    if card["type"] == "ranking_table":
        result.sort(key=lambda p: -p["value"])
    return result


def main(data):
    intent = data["intent"]
    category = intent.get("category", "overview")
    learned = data.get("learned", {}) if category == "channels" else {}
    datasets = {
        k: [
            r
            for r in rows
            if not learned.get("exclude_test")
            or not re.search("测试|内购|test", str(r.get("channel", "")), re.I)
        ]
        for k, rows in data["datasets"].items()
    }
    configs = [dict(c) for c in intent["cards"]]
    key = next(iter(datasets))
    if learned.get("net_roi") and not any(
        c["type"] == "kpi_card" and c["metric"] == "net_roi" for c in configs
    ):
        configs.append(
            dict(id="net_roi", type="kpi_card", title="净 ROI", metric="net_roi", dataset_id=key)
        )
    if learned.get("dual_axis") and not any(
        c["type"] == "dual_axis_combo" and c.get("secondary") == "net_roi" for c in configs
    ):
        configs.append(
            dict(
                id="channel_roi",
                type="dual_axis_combo",
                title="成交额与净 ROI",
                metric="gmv",
                secondary="net_roi",
                dataset_id=key,
                dimension="channel",
            )
        )
    # 多个查询使用相同日历。对比周期的数据保留在快照内，避免把历史基数加进当期。
    calendar = sorted(
        date.fromisoformat(str(r["date"])[:10])
        for rows in datasets.values()
        for r in rows
        if r.get("date")
    )
    days = int(intent.get("days", 30))
    if not 1 <= days <= 365 or not 1 <= len(configs) <= 24:
        raise ValueError("invalid dashboard size")
    end = calendar[-1] if calendar else None
    start = end - timedelta(days=days - 1) if end else None
    dates = [str(start + timedelta(days=i)) for i in range(days)] if start else []
    cards = []
    for cfg in configs:
        source = cfg.get("dataset_id", key)
        rows = datasets[source]
        current = rows
        previous = []
        if start and end and rows and rows[0].get("date"):
            current = [r for r in rows if str(start) <= str(r["date"])[:10] <= str(end)]
            offset = 365 if intent.get("comparison") == "yoy" else days
            previous = [
                r
                for r in rows
                if str(start - timedelta(days=offset))
                <= str(r["date"])[:10]
                <= str(end - timedelta(days=offset))
            ]
        metric = cfg["metric"]
        value = total(current, metric)
        base = total(previous, metric)
        unit = cfg.get(
            "unit",
            "%"
            if metric in RATIOS
            else "元"
            if metric in ("gmv", "gross_profit", "net_profit", "ad_spend")
            else "件",
        )
        kind = cfg["type"]
        card = dict(
            id=cfg["id"],
            type=kind,
            title=cfg.get("title", metric),
            dataset_id=source,
            metric=metric,
            dimension=cfg.get(
                "dimension", "date" if kind in ("trend_line", "dual_axis_combo") else "channel"
            ),
            secondary=cfg.get("secondary"),
            axis=cfg.get("axis", "dual" if kind == "dual_axis_combo" else "single"),
            polarity=cfg.get("polarity", "down_good" if metric in NEGATIVE else "up_good"),
            unit=unit,
            format="percent" if unit == "%" else "number",
            span=3 if kind == "kpi_card" else 6,
            value=value,
            delta=(value - base) / abs(base) if base else None,
        )
        card["series"] = points(current, card, dates) if kind != "kpi_card" else []
        cards.append(card)
    spec = dict(
        title=intent["title"],
        category=category,
        days=days,
        start=str(start) if start else None,
        end=str(end) if end else None,
        comparison=intent.get("comparison", "previous"),
        columns=12,
        filters=intent.get("filters", {}),
        cards=cards,
        callouts=intent.get("callouts", []),
    )
    values = {c["id"]: c["value"] for c in cards}
    default = "\n".join(f"[[{k}:{v}]]" for k, v in values.items())
    return dict(
        spec=spec,
        datasets=datasets,
        report=intent.get("report") or default,
        bindings=data.get("bindings", {k: {"resultId": k} for k in datasets}),
        values=values,
    )
