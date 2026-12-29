"""独立复算已授权快照，失败只返回定位信息，不签发部分通过回执。"""

import hashlib
import json
import math
import re
from datetime import date, timedelta

RATES = {
    "net_roi": ("net_profit", "ad_spend"),
    "gross_margin": ("gross_profit", "gmv"),
    "refund_rate": ("refunds", "orders"),
    "complaint_rate": ("complaints", "orders"),
    "stockout_rate": ("stockouts", "items"),
}
ANCHOR = re.compile(r"\[\[([a-zA-Z0-9_-]+):([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(%?)\]\]")


def measure(rows, field):
    if field in RATES:
        numerator, denominator = RATES[field]
        base = measure(rows, denominator)
        return measure(rows, numerator) / base if base else 0
    return math.fsum(float(row.get(field) or 0) for row in rows)


def main(data):
    spec = data["spec"]
    report = data["report"]
    learned = data.get("learned", {}) if spec["category"] == "channels" else {}
    errors = []
    cards = {c["id"]: c for c in spec["cards"]}

    def check(ok, code, cid, actual, expected, suggestion):
        if not ok:
            errors.append(
                dict(
                    code=code, card_id=cid, actual=actual, expected=expected, suggestion=suggestion
                )
            )

    check(
        cards and len(cards) == len(spec["cards"]),
        "CARD_ID",
        "dashboard",
        len(cards),
        "唯一",
        "补齐并去重卡片",
    )
    totals = {}
    for cid, c in cards.items():
        metric = c["metric"]
        kind = c["type"]
        rows = data["datasets"][c["dataset_id"]]
        previous = []
        if spec.get("start"):
            shift = timedelta(days=365 if spec["comparison"] == "yoy" else spec["days"])
            left = str(date.fromisoformat(spec["start"]) - shift)
            right = str(date.fromisoformat(spec["end"]) - shift)
            previous = [r for r in rows if left <= str(r.get("date", ""))[:10] <= right]
            rows = [
                r
                for r in rows
                if not r.get("date") or spec["start"] <= str(r["date"])[:10] <= spec["end"]
            ]
        value = measure(rows, metric)
        base = measure(previous, metric)
        delta = (value - base) / abs(base) if base else None
        check(c.get("delta") == delta, "DELTA", cid, c.get("delta"), delta, "复核基期和当前周期")
        series = c.get("series", [])
        check(
            math.isclose(value, c["value"], abs_tol=1e-7),
            "IDENTITY",
            cid,
            c["value"],
            value,
            "按快照重新汇总分子分母",
        )
        check(
            rows and (value or any(p["value"] for p in series)) and (kind == "kpi_card" or series),
            "EMPTY",
            cid,
            value,
            "非空且非全零",
            "调整时间窗或移除废卡",
        )
        if kind != "kpi_card":
            # 每个坐标也要复算，避免两项互换后总计仍然正确。
            groups = {}
            for row in rows:
                groups.setdefault(str(row.get(c["dimension"]) or "未分类"), []).append(row)
            labels = {p["label"] for p in series}
            ok = groups.keys() <= labels and len(labels) == len(series)
            for p in series:
                group = groups.get(p["label"], [])
                ok = ok and math.isclose(p["value"], measure(group, metric), abs_tol=1e-7)
                if c.get("secondary"):
                    ok = ok and math.isclose(
                        p.get("secondary", 0), measure(group, c["secondary"]), abs_tol=1e-7
                    )
            check(ok, "POINT_IDENTITY", cid, len(series), "逐项相等", "重算明细")
        if metric not in RATES:
            expected = totals.setdefault(metric, value)
            check(
                math.isclose(value, expected, abs_tol=1e-7),
                "CROSS_TOTAL",
                cid,
                value,
                expected,
                "统一同口径总计和分项",
            )
        if kind == "stacked_composition":
            share = math.fsum(p.get("share", 0) for p in series)
            check(
                abs(share - 100) <= 0.1000001
                and all(
                    value and abs(p.get("share", 0) - 100 * p["value"] / value) <= 0.1
                    for p in series
                ),
                "SHARE",
                cid,
                share,
                100,
                "重算各项占比",
            )
        secondary = c.get("secondary")
        if secondary:
            a, b = sorted(
                [max((abs(p.get(f, 0)) for p in series), default=0) for f in ("value", "secondary")]
            )
            check(
                (a and b < 100 * a) or (c["axis"] == "dual" and kind == "dual_axis_combo"),
                "AXIS",
                cid,
                c["axis"],
                "dual",
                "改用双轴折柱图",
            )
        if metric in {
            "refund_rate",
            "return_rate",
            "complaint_rate",
            "stockout_rate",
            "missing_rate",
        }:
            check(
                c["polarity"] == "down_good",
                "POLARITY",
                cid,
                c["polarity"],
                "down_good",
                "逆向指标上升标记为风险",
            )
        if learned.get("exclude_test"):
            check(
                all(
                    "channel" in r and not re.search("测试|内购|test", str(r["channel"]), re.I)
                    for r in rows
                ),
                "FILTER",
                cid,
                "渠道",
                "剔除测试",
                "按渠道取数后过滤",
            )
    for key, ok in (
        (
            "net_roi",
            any(c["metric"] == "net_roi" and c["type"] == "kpi_card" for c in cards.values()),
        ),
        (
            "dual_axis",
            any(
                c["type"] == "dual_axis_combo"
                and c["axis"] == "dual"
                and c.get("secondary") == "net_roi"
                for c in cards.values()
            ),
        ),
    ):
        check(not learned.get(key) or ok, "RECIPE", key, "缺失", key, "应用工作区配方")
    for owner, text in [("report", report)] + [
        (a["card_id"], a["text"]) for a in spec.get("callouts", [])
    ]:
        anchors = list(ANCHOR.finditer(text))
        check(
            (owner != "report" or anchors) and not re.search(r"\d|<[^>]*>", ANCHOR.sub("", text)),
            "ANCHOR",
            owner,
            "未引用",
            "逐项锚定",
            "使用 [[card_id:数值]] 并移除 HTML",
        )
        for match in anchors:
            cid, num, percent = match.groups()
            card = cards.get(cid, {})
            actual = float(num) / (100 if percent else 1)
            expected = [card.get("value"), card.get("delta")]
            check(
                math.isfinite(actual)
                and any(
                    x is not None
                    and math.isclose(x, actual, abs_tol=0.00005 if percent else 0.000001)
                    for x in expected
                ),
                "NARRATIVE",
                cid,
                num,
                expected,
                "引用对应卡片的精确数字",
            )
    signed = {key: data[key] for key in ("spec", "report", "bindings")}
    digest = hashlib.sha256(
        json.dumps(
            signed, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    return dict(
        valid=not errors,
        errors=errors[:48],
        warnings=[],
        validation_receipt=None if errors else digest,
    )
