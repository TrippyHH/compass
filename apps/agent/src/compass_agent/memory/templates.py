"""可信模板只输出业务白名单，记忆正文无权提供用途、标签或模型指令。"""

from xml.etree import ElementTree as XML

HINTS = {
    "user_preference": "仅作默认偏好，服从本轮要求。",
    "business_exception": "核对有效期，以当期数据验证例外。",
    "action_tracking": "跟踪目标，不能视为已完成。",
    "entity_alias": "消解简称，以权威语义层为准。",
    "decision_trace": "历史决策仅供对照，须实时查证。",
    "analytical_heuristic": "仅作候选假设，须实时查数。",
    "recent_user_focus": "用于消解指代，不能改变当前范围。",
}


def safe(value):
    return "".join(ch if ch.isprintable() else " " for ch in str(value))


def record(parent, row, *, detail=False, name="record"):
    kind = row["memory_type"]
    node = XML.SubElement(parent, name, id=safe(row["id"]), type=kind)
    for key in ("scope_level", "source_type", "valid_from", "valid_to", "version", "status"):
        if row.get(key) is not None:
            node.set(key, safe(row[key]))
    XML.SubElement(node, "usage_hint").text = HINTS[kind]
    XML.SubElement(node, "content").text = safe(row["content"])
    if detail:
        for key in ("source_run_id", "evidence_snippet"):
            if row.get(key):
                XML.SubElement(node, key).text = safe(row[key])
        for tag in row.get("entity_tags", []):
            XML.SubElement(node, "tag").text = safe(tag)


def render(result, detail=False):
    root = XML.Element("memory_detail" if detail else "memory_search_result")
    if detail:
        record(root, result["item"], detail=True)
        for side in ("previous", "following"):
            if result.get(side):
                record(root, result[side], name=side)
    else:
        nodes = XML.SubElement(root, "records")
        for row in result["items"]:
            record(nodes, row)
    return XML.tostring(root, encoding="unicode")
