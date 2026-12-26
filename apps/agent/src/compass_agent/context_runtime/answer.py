"""第三版回答协议。只有主任务的独立回答帧允许发布增量。"""

import csv
import io
import json
import re
from uuid import uuid5

from compass_agent.context_runtime.delivery import Delivery, _csv_cell, query_observations
from compass_agent.schemas import (
    AnalysisFileNone,
    DashboardDocumentV1,
    DashboardWidget,
    RunCompleted,
)


def ordered_evidences(state):
    # 只有已执行成功的回执能占用编号，跳过控制指令和写入前的预览。
    items = []
    seen = set()
    for step in state.steps:
        for call, result in zip(step.tool_calls, step.tool_results, strict=False):
            name = call.function.name
            if result.status != "ok" or name in {"final_answer", "todo_write", "goal"}:
                continue
            data = json.loads(result.observation_json)
            if isinstance(data, dict) and data.get("status") in {
                "error",
                "denied",
                "pending",
                "rejected",
            }:
                continue
            if not data:
                continue
            key = (name, json.dumps(data, sort_keys=True, ensure_ascii=False))
            if key in seen:
                continue
            seen.add(key)
            items.append({"tool": name, "callId": call.id, "observation": data})
    # 按实际执行顺序编号，优先保留最近结果，避免无限制复写历史。
    selected = []
    size = 0
    for item in reversed(items):
        size += len(json.dumps(item, ensure_ascii=False).encode())
        if size > 48 * 1024 or len(selected) >= 64:
            break
        selected.append(item)
    return [dict(ordinal=i, **value) for i, value in enumerate(reversed(selected), 1)]


def citations(body, evidence, run_id):
    anchors = []
    details = {}
    for match in re.finditer(r"\^\[(\d{1,2})\]\^|(?<!\^)\[(\d{1,2})\](?![\^(])", body):
        n = int(match[1] or match[2])
        if not 1 <= n <= len(evidence) or len(anchors) >= 96:
            continue
        item = evidence[n - 1]
        key = str(uuid5(run_id, "answer:" + str(n)))
        anchors.append(dict(citationId=key, ordinal=n, start=match.start(), end=match.end()))
        name = item["tool"]
        kind = {
            "query_metric": "metric",
            "read_document": "knowledge",
            "get_metric_definition": "definition",
        }.get(name, "detail")
        # 点击只回看当时通过校验的快照，不根据模型给出的 ID 读取任意原件。
        details[key] = dict(
            citationId=key,
            claimId=key,
            revision=1,
            status="supported",
            statement=body[: match.start()].splitlines()[-1][-300:]
            if body[: match.start()]
            else name,
            sources=[
                dict(
                    kind=kind,
                    title=name,
                    version="3",
                    locator=item["callId"],
                    scope="本次运行",
                    excerpt=json.dumps(item["observation"], ensure_ascii=False)[:1500],
                )
            ],
        )
    return {"anchors": anchors, "details": details}


def complete_answer(body, mode, artifact, evidence, journal, state, step):
    result = RunCompleted(
        status="completed", finalAnswer=body, file=AnalysisFileNone(status="none")
    )
    if mode == "evidence":
        result._citations = citations(body, evidence, journal.run_id)
    if not artifact:
        return result
    key = f"root/model:{step.id}"
    if artifact == "markdown":
        file = Delivery(key, "report", "report.md", "text/markdown", body.encode())
    else:
        # 仅导出宿主实际收到的表格，不能把模型生成的文本伪装成明细。
        widgets = []
        for ref, record in query_observations(state).items():
            if not record.get("columns") or not record.get("rows") or record.get("truncated"):
                continue
            try:
                widgets.append(
                    DashboardWidget(
                        kind="table",
                        title=f"查询结果 {len(widgets) + 1}",
                        factRef=ref,
                        columns=record["columns"],
                        rows=record["rows"],
                    )
                )
            except ValueError:
                continue
        if not widgets:
            # 运行结果是冻结模型，复制时保留既有引用和已流出的原文。
            return result.model_copy(
                update={"final_answer": body + "\n\n本轮未取得完整可导出的表格，未生成附件。"}
            )
        if artifact == "dashboard":
            doc = DashboardDocumentV1(
                schemaVersion=1,
                title="分析看板",
                scope="本轮授权查询",
                asOf=journal.context_date.isoformat(),
                widgets=widgets[-24:],
            )
            file = Delivery(
                key,
                "dashboard",
                "dashboard.json",
                "application/json",
                doc.model_dump_json(by_alias=True).encode(),
            )
        else:
            stream = io.StringIO(newline="")
            writer = csv.writer(stream)
            for row in [widgets[-1].columns, *widgets[-1].rows]:
                writer.writerow([_csv_cell(cell) for cell in row])
            file = Delivery(
                key, "table", "analysis.csv", "text/csv", stream.getvalue().encode("utf-8-sig")
            )
    if len(file.data) <= 512 * 1024:
        result._delivery = file
    else:
        return result.model_copy(
            update={"final_answer": body + "\n\n附件超过大小限制，请缩小数据范围。"}
        )
    return result
