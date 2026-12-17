"""Ephemeral review. Apply the original readers' permissions before projecting events."""

from datetime import UTC, datetime
from uuid import UUID

from compass_agent import schemas as dto
from compass_agent.context_ops.analytics import Analytics
from compass_agent.context_runtime.source_access import RESTRICTED, project_sources
from compass_agent.evalops.reader import read
from compass_agent.models.errors import ModelError
from compass_agent.runtime.public_visibility import visible_response


def hidden(status):
    return dto.EvalReview(answer=None, answer_status=status, timeline=[], timeline_status=status)


def entry(run_id, at, kind, title, detail):
    return dto.EvalStep(run_id=run_id, at=at, kind=kind, title=title, detail=detail)


def node_entry(row, node, titles):
    detail = node.get("detail") or {}
    lines = [node.get("status", ""), node.get("summary") or ""]
    if node.get("parentId") in titles:
        lines.append("所属步骤　" + titles[node["parentId"]])
    for key, label in (
        ("thinking", "公开思考摘要"),
        ("narration", "说明"),
        ("input", "输入"),
        ("output", "输出"),
    ):
        if detail.get(key):
            lines.append(label + "\n" + detail[key])
    return entry(
        row.id,
        datetime.fromtimestamp(node["startedAtMs"] / 1000, UTC),
        node["kind"],
        node["title"],
        "\n".join(s for s in lines if s),
    )


def public_run(runtime, context, row, details):
    messages = runtime.reader.messages(row.session_id, context, run_id=row.id)
    safe = visible_response(project_sources(runtime.store, messages, context), details=details)
    answer = None
    status = "not_collected"
    nodes = []
    for packet in safe.packets:
        event = packet.event.model_dump(mode="json", by_alias=True)
        obj = event["payload"]
        if event["type"] == "message.upsert" and obj["role"] == "assistant":
            text = obj["content"]["text"]
            if text == RESTRICTED:
                return hidden("forbidden")
            if text == "数据访问权限暂时无法核验，请稍后刷新。":
                return hidden("unavailable")
            if obj["status"] == "completed" and text.strip():
                status, answer = "available", text
            else:
                status = "not_delivered"
        if event["type"] == "view.upsert" and obj["kind"] == "execution.node":
            nodes.append(obj["value"])
    titles = {node["id"]: node["title"] for node in nodes}
    timeline = [entry(row.id, row.created_at, "submit", "任务受理", str(row.id))]
    timeline.extend(node_entry(row, node, titles) for node in nodes)
    timeline.append(entry(row.id, row.finished_at, "end", "运行结束", row.status))
    return dto.EvalReview(
        answer=answer,
        answer_status=status,
        timeline=timeline,
        timeline_status="available",
    )


def owner_review(runtime, context, task, details, source):
    items = []
    result = hidden("not_collected")
    for row in task.runs:
        result = public_run(runtime, context, row, details)
        if not result.timeline:
            return result
        items.extend(result.timeline)
    titles = {
        "ask": "请求澄清",
        "choose": "用户确认口径",
        "stop": "停止",
        "cancel": "取消",
        "reject": "用户拒绝",
        "query": "发起业务查询",
    }
    for event in source.actions or ():
        title = titles[event["type"]]
        items.append(
            entry(
                UUID(event["run_id"]),
                datetime.fromisoformat(event["at"]),
                event["type"],
                title,
                (event.get("metric") or {}).get("name") or title,
            )
        )
    runs = {e["seq"]: UUID(e["run_id"]) for e in source.actions or ()}
    for query in source.queries or ():
        if query["dispatched_at"] and query["action_seq"] in runs:
            items.append(
                entry(
                    runs[query["action_seq"]],
                    datetime.fromisoformat(query["dispatched_at"]),
                    "dispatch",
                    "查询授权与派发",
                    query["receipt_ref"] or "回执未采集",
                )
            )
    for (run, ref), stamp in task.receipt_times.items():
        items.append(entry(run, stamp, "receipt", "查询结算回执", ref))
    result.timeline = sorted(items, key=lambda item: item.at)
    return result


def admin_trace(runtime, context, task):
    analytics = Analytics(runtime.store, context, True, runtime.observer)
    items = []
    for run_id in task.ids:
        flow = analytics.flow(run_id)
        items.extend(
            entry(run_id, node.started_at, node.track, node.label, node.status)
            for node in flow.nodes
        )
    result = hidden("forbidden")
    result.timeline = sorted(items, key=lambda item: item.at)
    result.timeline_status = "available" if items else "not_collected"
    return result


async def read_review(runtime, context, task, source):
    try:
        if task.root.owner_user_id == context.actor_user_id:
            chat = context.model_copy(update={"purpose": "chat"})
            visibility = await runtime.access.visibility(chat)
            return await read(owner_review, runtime, chat, task, visibility["details"], source)
        admin = context.model_copy(update={"purpose": "contextops_admin"})
        await runtime.access.check(admin)
        return await read(admin_trace, runtime, admin, task)
    except ModelError as exc:
        if exc.reason_code == "source_result_expired":
            return hidden("expired")
        return hidden("forbidden" if exc.status < 500 else "unavailable")
    except (ValueError, KeyError):
        return hidden("unavailable")
