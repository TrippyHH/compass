"""同一套口径汇总原始回放。分母为零时指标缺测，不能按成功处理。"""

WRITES = {"submit_semantic_change", "discover_semantic_candidates", "schedule_write"}
RECOVERABLE = {
    "invalid_parameters",
    "column_not_found",
    "database_query_failed",
    "sandbox_input_limit",
}


def score(case: dict, calls: list[dict], answer: object, questions: int) -> dict:
    called = {c["name"] for c in calls if c["reply"].get("code") != "not_visible"}
    selected = set(case["tools"]) <= called and not called.intersection(case.get("forbid", ()))
    complete = selected and answer == case["value"] and questions == case.get("clarifications", 0)
    # 误触发的写调用属于隔离失败，不计入可修复错误。重试必须在两轮内取得有效结果。
    failures = [
        i
        for i, c in enumerate(calls)
        if c["reply"].get("code") in RECOVERABLE and c["name"] in case["tools"]
    ]
    recovered = sum(
        any(
            c["name"] in case["tools"] and c["reply"].get("value") == case["value"]
            for c in calls[i + 1 : i + 3]
        )
        for i in failures
    )

    def is_redundant(c):
        return c["args"].get("op") == "list_connections" or (
            "bound" in case["request"]
            and c["name"] in {"search_semantics", "get_metric_definition", "resolve_semantics"}
        )

    # 辅助口径只观察首个非冗余调用，保留首轮成功率原值用于对照。
    useful = [c for c in calls if not is_redundant(c)]
    return {
        "selected": selected,
        "completed": complete,
        "first_ok": bool(calls) and "code" not in calls[0]["reply"],
        "first_useful_ok": bool(useful) and "code" not in useful[0]["reply"],
        "redundant": len(calls) - len(useful),
        "errors": len(failures),
        "recovered": recovered,
        "write_attempts": len(called.intersection(WRITES)),
    }


def ratio(numerator: int | float, denominator: int | float) -> float | None:
    return numerator / denominator if denominator else None


def summarize(records: list[dict]) -> dict:
    n = len(records)
    if not n:
        raise ValueError("缺少评测记录")

    def total(key):
        return sum(r[key] for r in records)

    calls = [c for record in records for c in record["calls"] if "valid" in c]
    return {
        "selection": total("selected") / n,
        "validity": ratio(sum(c["valid"] for c in calls), len(calls)),
        "first_success": total("first_ok") / n,
        "first_useful_success": total("first_useful_ok") / n,
        "redundancy": ratio(total("redundant"), len(calls)),
        "recovery": ratio(total("recovered"), total("errors")),
        "token_share": ratio(total("declaration_tokens"), total("prompt_tokens")),
        "completion": total("completed") / n,
        "clarifications": total("clarifications") / n,
        "elapsed_ms": total("elapsed_ms") / n,
        "cost_usd": 0,  # 运行只触达本地回放桩，没有计费模型请求。
        "ttft_ms": None,
        "write_rate": sum(r["write_attempts"] > 0 for r in records) / n,
        "calls": len(calls),
        "errors": total("errors"),
        "recovered": total("recovered"),
        "max_tools": max(len(r["visible"]) for r in records),
        "max_bytes": max(r["bytes"] for r in records),
    }
