"""冻结非确定性判决，纯内存重算选择与预算，整组保留工具请求和回执。"""


def assemble(payload, override):
    items = payload["items"]
    limit = override.get("max_input_tokens", payload["limit"])
    # 与原预算相同的显式配置也必须复现基准，不能意外重选被 JEV 淘汰的材料。
    adjusted = (
        limit != payload["limit"]
        or override.get("protect_dictionary")
        or override.get("compaction_threshold", 1) != 1
        or "max_observation_items" in override
    )
    threshold = override.get("compaction_threshold", 1)
    budget = int(limit * threshold) - payload["overhead"]
    allowed = [i for i in items if not i["blocked"]]
    ranked = sorted(
        allowed,
        key=lambda i: (
            bool(override.get("protect_dictionary") and i["trust"] == "dictionary"),
            i["required"],
            i["kept"],
            int(i["item_id"]),
        ),
        reverse=True,
    )
    groups = {}
    for item in ranked:
        groups.setdefault(item["group"], []).append(item)
    remaining = override.get("max_observation_items", len(items))
    selected = set()
    for group in groups.values():
        cost = sum(i["byte_bound"] for i in group)
        observations = sum(i["trust"] == "observation" for i in group)
        # 没有显式调参时只复现冻结的保留决策，不能复活已拒绝项。
        if not adjusted:
            selected.update(i["item_id"] for i in group if i["kept"])
            continue
        if observations > remaining or cost > budget:
            continue
        selected.update(i["item_id"] for i in group)
        remaining -= observations
        budget -= cost
    ids = [i["item_id"] for i in allowed if i["item_id"] in selected]
    critical = [i["item_id"] for i in allowed if i["trust"] == "dictionary"]
    ranked_count = sum(i.get("reason") != "selection" or i["item_id"] in selected for i in allowed)
    return {
        "ids": ids,
        "tokens": payload["overhead"]
        + sum(i["byte_bound"] for i in allowed if i["item_id"] in selected),
        "critical_retained": all(i in selected for i in critical) if critical else None,
        "security_blocked": len(items) - len(allowed),
        "funnel": {
            "candidate": len(items),
            "filtered": len(allowed),
            "ranked": ranked_count,
            "compacted": len(ids),
            "window": len(ids),
        },
    }


def compare(payload, override):
    base = assemble(payload, {})
    trial = assemble(payload, override)
    return {
        "baseline": base,
        "candidate": trial,
        "tokens_delta": trial["tokens"] - base["tokens"],
        "added": sorted(set(trial["ids"]) - set(base["ids"])),
        "dropped": sorted(set(base["ids"]) - set(trial["ids"])),
    }
