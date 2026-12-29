"""离线只读工具。只接收问题、授权切片和工具回执，不接收题号、标准答案或实验组。"""

import re


def month(question):
    # 统计窗以提问中的首个日期为准，后文提及的活动月份属于待核验对象。
    match = re.search(r"(?:\d{4}-)?(\d{1,2})(?:-\d{2}| 月)", question)
    if match is None:
        raise ValueError("问题缺少月份")
    return int(match[1])


def total(rows, key):
    return sum(row[key] for row in rows)


def by_month(data, key, m):
    return [row for row in data[key] if row["m"] == m]


def channels(data, m):
    def group(period):
        return {r["channel_name"]: r["amount"] for r in by_month(data, "monthly", period)}

    before, after = group(m - 1), group(m)
    diff = {name: after[name] - before[name] for name in before}
    drag = min(diff, key=lambda name: diff[name])
    lift = max(diff, key=lambda name: diff[name])
    delta = sum(diff.values())
    assert delta == sum(after.values()) - sum(before.values())
    facts = dict(delta=delta / 100, worst=drag, drag=diff[drag] / 100)
    if delta < 0 and diff[drag] / delta >= 0.85 and max(diff.values()) < -delta * 0.15:
        # 支付侧和订单行侧只比较贡献方向，不能把下单净额当作实收金额。
        categories = {r["category_name"]: r["amount"] for r in by_month(data, "coat", m - 1)}
        for row in by_month(data, "coat", m):
            categories[row["category_name"]] -= row["amount"]
        facts.update(
            share=100 * diff[drag] / delta,
            category=max(categories, key=lambda k: categories[k]),
            maturity=data["intervention"].split("maturity ")[1],
        )
    else:
        facts.update(
            best=lift,
            lift=diff[lift] / 100,
            ending=data["campaign"].get(drag),
            starting=data["campaign"].get(lift),
        )
    return facts


def margin(data, m):
    def period(k):
        groups = by_month(data, "margin", k)
        revenue, cost = total(groups, "rev"), total(groups, "cost")
        # 按品类求和必须和不连维表的原始分录闭合，否则停止评测。
        if revenue - cost != data["ledger"][str(k)]:
            raise ValueError("毛利与原始会计分录不一致")
        return (
            100 * (revenue - cost) / revenue,
            {
                g["category_name"]: (g["rev"] / revenue, 100 * (g["rev"] - g["cost"]) / g["rev"])
                for g in groups
            },
        )

    before, a = period(m - 1)
    after, b = period(m)
    if set(a) != set(b):
        raise ValueError("样本跨期分组不完整")
    # Kitagawa 对称分解，交互项各半。不对中间结果取整。
    mix = sum((b[k][0] - w) * (b[k][1] + r) / 2 for k, (w, r) in a.items())
    rate = sum((b[k][1] - r) * (b[k][0] + w) / 2 for k, (w, r) in a.items())
    if abs(after - before - mix - rate) > 1e-8:
        raise ValueError("分解残差超限")
    dominant = max(a, key=lambda k: a[k][0] - b[k][0])
    facts = dict(
        before=before,
        after=after,
        rate=rate,
        mix=mix,
        category=dominant,
        weight0=a[dominant][0] * 100,
        weight1=b[dominant][0] * 100,
        rising=any(b[k][1] > a[k][1] and b[k][0] > a[k][0] for k in a),
        share=round(round(mix, 2) / round(after - before, 2) * 100, 1),
    )
    for i, k in enumerate((m - 1, m)):
        groups = by_month(data, "margin", k)
        facts[f"unit{i}"] = total(groups, "delivered") / total(groups, "units") / 100
        for row in by_month(data, "discount", k):
            facts[f"discount{i}"] = 100 * row["discount"] / row["gross"]
    facts["exclude_cost"] = facts["unit1"] < facts["unit0"]
    return facts


def cohort(data, m):
    rows = by_month(data, "cohort", m)
    return {r["channel_name"]: 100 * r["refunded"] / r["amount"] for r in rows} | {
        "大盘": 100 * total(rows, "refunded") / total(rows, "amount")
    }


def experiments(data, m):
    rates = cohort(data, m)
    a, b, c, d = data["experiments"]
    return dict(
        refund=rates["微信小程序"],
        all_refund=rates["大盘"],
        conv_diff=100 * (b["buyers"] / b["assigned"] - a["buyers"] / a["assigned"]),
        guard_diff=100 * (b["refunded"] / b["paid"] - a["refunded"] / a["paid"]),
        # 预注册 1:1 分流，卡方自由度 1，显著性水平 0.001。
        srm=(c["assigned"] - d["assigned"]) ** 2 / (c["assigned"] + d["assigned"]) > 10.828,
    )


def mismatch(data, m):
    rows = by_month(data, "refund", m)
    refunds = total(rows, "amount")
    prior, now = (cohort(data, k)["大盘"] for k in (m - 1, m))
    return dict(
        ratio=100 * refunds / total(by_month(data, "monthly", m), "amount"),
        prior=prior,
        cohort=now,
        quality_worse=now > prior,
        lag=100 * sum(r["amount"] for r in rows if r["origin"] < m) / refunds,
    )


def stock(data):
    failures = [r for r in data["stock"] if r["outcome"] == "INSUFFICIENT"]
    delay = next(r for r in data["restock"] if r["revised"])
    transfer = next(r for r in data["restock"] if r["doc_type"] == "TRANSFER")
    restored = min(
        r["d"] for r in data["stock"] if r["outcome"] == "COMMITTED" and r["d"] > failures[-1]["d"]
    )
    assert restored == transfer["expected"]
    return dict(
        failures=total(failures, "n"),
        start=failures[0]["d"],
        end=failures[-1]["d"],
        origin=transfer["from_site_id"],
        restored=restored,
        cause=delay["reason_code"],
        revised=delay["revised"],
    )


def stores(data):
    years = sorted({r["yr"] for r in data["stores"]})
    old = {r["site_id"]: r["rev"] for r in data["stores"] if r["yr"] == years[0]}
    current = {r["site_id"]: r["rev"] for r in data["stores"] if r["yr"] == years[1]}
    same = sum(current[i] for i in old.keys() & current.keys())
    new = next(i for i in current if i not in old)
    return dict(
        total=sum(current.values()) / 100,
        same=same / 100,
        same_change=100 * (same / sum(old.values()) - 1),
        site=new,
        new=current[new] / 100,
    )


def solve(question, data, instructions):
    """同一离线策略按当前上下文选择核验深度，基线也能算出直接点明的维度。"""
    facts = {}
    excluded = []
    docs = data["documents"]
    promo = docs["scenarios/promotion-plan.md"]
    verify = "read_document" in instructions and "生效" in instructions
    period_match = f"{month(question)}月" in promo.splitlines()[0] if " 月" in question else False
    if "毛利" in question:
        if "margin" not in data:
            facts = {f"east{i}": r["rev"] / 100 for i, r in enumerate(data["east"])}
            if "权限" in instructions:
                facts["unverified"] = "成本与跨区数据"
        else:
            facts = margin(data, month(question))
            if "结构效应" not in instructions or "对称" not in instructions:
                facts = {k: facts[k] for k in ("before", "after", "unit0", "unit1")}
            elif verify and facts["rising"]:
                excluded.append("全线降价")
        if verify:
            facts["campaign"] = period_match
            if not period_match:
                excluded.append("跨期促销")
    elif "锁库" in question:
        facts = stock(data)
        if not verify:
            facts = {k: facts[k] for k in ("failures", "start", "end")}
    elif "门店" in question:
        facts = stores(data)
        if "同店" not in instructions:
            facts = {"total": facts["total"]}
    elif "退款" in question:
        m = month(question)
        if "现金流" in question:
            facts = mismatch(data, m)
            if "原订单" not in instructions:
                facts = {"ratio": facts["ratio"]}
        else:
            facts = experiments(data, m)
            if "实验" not in instructions:
                facts = {k: facts[k] for k in ("refund", "all_refund")}
    elif "零成交" in question:
        first, second, last = data["watermark"]
        facts = dict(at_cutoff=first["orders"], before=first["rev"] / 100, after=last["rev"] / 100)
        if "水位" in instructions and "延迟" in docs["scenarios/source-delay.md"]:
            facts.update(recovered=second["orders"], cause=first["status"])
            if (
                verify
                and second["orders"] > first["orders"]
                and "补齐" in docs["scenarios/source-recovery.md"]
            ):
                excluded.append("真实零成交")
                if not period_match:
                    excluded.append("跨期促销")
    else:
        facts = channels(data, month(question))
        if not verify:
            facts = {k: v for k, v in facts.items() if k not in ("maturity", "starting", "ending")}
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in facts.items()}, excluded
