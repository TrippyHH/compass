"""极简声明只描述模型要决定的内容，内部继续执行原校验、事务与审批。"""

from datetime import date, timedelta
from uuid import uuid5

from compass_agent.tools.contracts import ToolRejected


def period(args):
    # 对话面向自然日闭区间，查询引擎约定左闭右开。
    end = date.fromisoformat(args["end"])
    if end == date.max:
        raise ValueError
    return {**args, "end": (end + timedelta(days=1)).isoformat()}


def normalize(name, args, context):
    data = dict(args)
    if name == "database_query":
        data.setdefault("op", "query")
    elif name == "schedule_read" and "operation" not in data:
        if "scheduleId" in data:
            return {"operation": "get", "scheduleId": data["scheduleId"]}
        return {"operation": "list", "q": data.get("query")}
    elif name == "search_semantics" and "kind" in data:
        data["kinds"] = [data.pop("kind")]
    elif name == "search_documents" and data.get("businessDate"):
        data["historical"] = True
    elif name == "resolve_semantics":
        params = {k: data.pop(k) for k in ("start", "end", "filters", "group_by") if k in data}
        if params:
            if not {"start", "end"} <= params.keys():
                raise ToolRejected("needs_clarification")
            data["parameters"] = period(params)
    elif name == "query_metric":
        if "compare_to" in data and "drilldown_from" in data:
            raise ValueError
        if "drilldown_from" in data:
            data.update(operation="drilldown", parent_group=data.pop("drilldown_from") or "total")
        if "compare_to" in data:
            data["operation"] = "compare"
    elif name == "submit_semantic_change":
        key = uuid5(context.run_id, f"submit:{context.step_id}:{context.call_id}")
        data.setdefault("request_key", str(key))
    elif name == "discover_semantic_candidates" and "spec" in data:
        mode = data.get("mode", "suggest")
        draft = {"fields": data["spec"], "trigger": "suggest" if mode == "suggest" else "requested"}
        if mode == "revise":
            draft["revise_metric"] = data["targetMetric"]
        if mode == "suggest":
            draft["reuse_reason"] = data["spec"].get("summary") or "供后续同口径分析复用"
        if "resultRef" in data:
            draft["result_ref"] = data["resultRef"]
        return draft
    elif name == "goal" and "action" in data:
        action = data["action"]
        if action == "propose":
            return {
                "op": action,
                "contract": {
                    "objective": data["objective"],
                    "acceptance": [
                        {"id": f"a{i}", "text": v} for i, v in enumerate(data["acceptance"], 1)
                    ],
                },
            }
        if action == "block":
            return {"op": action, "reason": data["finding"]}
        if action == "record":
            if any(not 1 <= i <= 10 for i in data.get("acceptanceIndexes", [])):
                raise ValueError
            return {
                "op": action,
                "items": [
                    {
                        "key": "f" + uuid5(context.run_id, context.call_id).hex,
                        "type": "conclusion",
                        "title": data["finding"][:200],
                        "text": data["finding"],
                        "evidenceIds": data["evidenceIds"],
                        "acceptanceIds": [f"a{i}" for i in data.get("acceptanceIndexes", [])],
                    }
                ],
            }
        # 完成版本在持锁事务内解析，不能在这里读取可变版本破坏恢复摘要。
        return {"op": "complete", "expectedRevision": 1, "useCurrent": True}
    elif name == "report_to_parent" and "kind" not in data:
        ids = data.pop("evidenceIds", [])
        data.setdefault("status", "completed")
        if ids:
            data["findings"] = [{"statement": data["summary"][:500], "evidenceIds": ids}]
        return {"kind": "final", "result": data}
    return data
