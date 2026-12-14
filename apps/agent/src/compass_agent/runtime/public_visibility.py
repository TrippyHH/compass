"""Deterministic tool summaries and current-view filtering shared by snapshot and SSE."""

from copy import deepcopy

from compass_agent.schemas import AgentResponse

SUMMARY = {"policy": "summary", "inputPreview": None, "outputPreview": None, "language": "text"}
REVOKED_MESSAGE_TEXT = (
    "当前账号缺少此回答所依赖数据来源的读取权限，原始正文与关联产物已隐藏。"
    "请联系工作区管理员核对数据连接与区域/列级权限后重新查询。"
)


def public_event(event, *, details=True):
    value = deepcopy(event)
    if value["type"] != "view.upsert":
        return value
    obj = value["payload"]
    if obj["kind"] == "execution.node":
        node = obj["value"]
        # Legacy preview strings predate the authorized execution detail projection.
        node["display"] = dict(SUMMARY)
        if not details:
            node.pop("detail", None)
            if (node.get("origin") or {}).get("kind") == "mcp":
                node["origin"] = None
        if node.get("executor"):
            node["executor"]["environmentId"] = None
        if node["kind"] == "tool" and not details:
            node["title"] = {
                "retail_sales": "比较渠道实付金额",
                "database_query": "查询经营数据",
                "python_analysis": "生成分析图表",
            }.get((node.get("origin") or {}).get("toolName", ""), "工具调用")
            node["summary"] = {
                "completed": "工具已完成。",
                "empty": "未查询到结果。",
                "failed": "工具未完成。",
                "waiting": "等待执行确认。",
                "canceled": "调用已终止。",
                "incomplete": "结果待确认。",
            }.get(node["status"], "正在执行工具。")
    elif obj["kind"] == "timeline":
        progress = obj["value"]["event"]
        payload = progress["payload"]
        if progress["type"] == "tool.started":
            payload["inputPreview"] = None
            if not details:
                payload["params"] = None
        elif progress["type"] == "tool.finished":
            payload["resultPreview"] = None
            if not details:
                obj["value"]["event"] = {
                    "type": "stream.extension",
                    "payload": {
                        "name": "compass.runtime.tool_summary",
                        "version": 1,
                        "required": False,
                        "data": {"status": payload["status"], "summary": "工具调用状态已更新。"},
                    },
                }
    return value


def visible_response(response, *, details):
    value = response.model_dump(mode="json", by_alias=True)
    for packet in value["packets"]:
        packet["event"] = public_event(packet["event"], details=details)
    return AgentResponse.model_validate(value)


def redact_revoked_response(
    response,
    *,
    revoked_message_ids: frozenset[str] = frozenset(),
    revoked_artifact_ids: frozenset[str] = frozenset(),
    revoked_run_ids: frozenset[str] = frozenset(),
):
    """按当前读时来源撤权集合脱敏历史快照或 SSE 响应，绝不外泄已失权正文、增量与产物。"""
    if not revoked_message_ids and not revoked_artifact_ids and not revoked_run_ids:
        return response
    value = response.model_dump(mode="json", by_alias=True)
    filtered = []
    for packet in value["packets"]:
        run_id = str(packet.get("runId") or "")
        event = packet["event"]
        etype = event.get("type")
        # 1. 已失权 Run 禁止回放任何原始增量片段，防绕过读时撤权
        if etype == "message.delta" and run_id in revoked_run_ids:
            continue
        # 2. 失权助手消息替换为安全受限提示，保留结构与 revision 避免前端状态机报错
        if etype == "message.upsert":
            payload = event["payload"]
            mid = str(payload.get("messageId") or "")
            if mid in revoked_message_ids or (
                payload.get("role") == "assistant" and run_id in revoked_run_ids
            ):
                payload["content"] = {"text": REVOKED_MESSAGE_TEXT}
        # 3. 失权产物引用直接隐藏；关联 Run 的执行节点与时间线收窄为摘要视图
        elif etype == "view.upsert":
            obj = event["payload"]
            if obj.get("kind") == "artifact":
                art_id = str(obj.get("objectId") or "")
                val_id = str((obj.get("value") or {}).get("id") or "")
                if (
                    art_id in revoked_artifact_ids
                    or val_id in revoked_artifact_ids
                    or run_id in revoked_run_ids
                ):
                    continue
            elif run_id in revoked_run_ids:
                packet["event"] = public_event(event, details=False)
        filtered.append(packet)
    value["packets"] = filtered
    if value.get("mode") == "delta":
        if not filtered:
            return None
        if value.get("cursors"):
            value["cursors"][0]["seq"] = filtered[-1]["seq"]
    return AgentResponse.model_validate(value)
