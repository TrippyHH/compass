"""受管意图分类器与二元交付形式识别（对应 TECH_DESIGN.md §2.2 与 AC-A1）。

核心特性：
- 分类请求直接读取 Run 绑定代次中的 ``support/routing/scenes.json``（40 场景描述与示例）
  和 ``support/routing/instructions.json``，使 PromptOps 在线编辑的描述/示例实时参与分类；
- 产出内部二元结果 ``DeliveryIntent(scene_id, deliverable)``，在保留原 40 场景分类与
  clarify / restricted / handoff / off-topic 规则的同时区分问答、分析、看板与报告四类交付；
- 当 JEV 或 Flash 返回单字段时，按场景固定路由属性与交付规则确定性补齐，仍不清楚则澄清。
"""

from __future__ import annotations

import json
from typing import Any, cast

from sqlalchemy.orm import Session

from compass_agent.context_runtime.contracts import DeliverableType, DeliveryIntent, TaskType
from compass_agent.models.errors import ModelError
from compass_agent.promptops.reader import PromptReader
from compass_agent.routing.config import POLICY
from compass_agent.routing.dictionary import features_for, intent_for_scene
from compass_agent.schemas import (
    ChatMessage,
    DecisionInput,
    DecisionQuestion,
    GenerateInput,
    Intent,
    StrictModel,
)

DELIVERABLE_CHOICES: dict[str, str] = {
    "business_qa": "经营问答：核对单个或少量指标口径、具体读数、业务规则或直接处理意见。",
    "data_analysis": "数据分析：多维对比、归因拆解、趋势诊断，可附表、图或导出 CSV。",
    "dashboard": "看板创建：构建可重开的只读经营概览看板快照（多指标卡片、表格与图表）。",
    "business_report": "经营报告：生成结构化、可下载的完整周报/月报/专题分析 Markdown 报告。",
    "clarify": "信息不足或交付意图不明，需要先向用户发起最小澄清。",
}


class ManagedScenePrediction(StrictModel):
    """受管 Flash 分类器的严格结构化输出契约。"""

    scene_id: str
    deliverable: DeliverableType = "business_qa"


def load_routing_assets(
    session: Session,
    reader: PromptReader,
    generation: int,
) -> tuple[dict[str, Any], dict[str, str]]:
    """从 Run 固定代次加载 40 场景聚合 JSON 与分类引导指令 JSON。"""
    scenes_p, instr_p = reader.load_exact(
        session,
        generation,
        ("support/routing/scenes.json", "support/routing/instructions.json"),
    )
    scenes_data = json.loads(scenes_p.body)
    instr_data = json.loads(instr_p.body)
    instructions = instr_data.get("instructions", {})
    if not isinstance(scenes_data, dict) or not isinstance(instructions, dict):
        raise ModelError("prompt_generation_incomplete", 503)
    return scenes_data, {str(k): str(v) for k, v in instructions.items()}


def scene_criteria(scenes_data: dict[str, Any]) -> dict[str, str]:
    """将已发布的 40 场景 JSON（含在线编辑后的描述与识别示例）拼装为分类标签释义字典。"""
    criteria: dict[str, str] = {}
    for entry in scenes_data.get("scenes", ()):
        if not isinstance(entry, dict):
            continue
        sid = str(entry.get("scene_id") or "").strip()
        if not sid:
            continue
        name = str(entry.get("name") or "").strip()
        desc = str(entry.get("description") or "").strip()
        examples = [str(x).strip() for x in (entry.get("examples") or ()) if str(x).strip()]
        text = f"{name}：{desc}" if name else desc
        if examples:
            text += " 例：" + "；".join(examples[:3])
        criteria[sid] = text
    return criteria


def managed_decision_input(
    value: GenerateInput,
    *,
    scenes_data: dict[str, Any],
    instructions: dict[str, str],
) -> DecisionInput:
    """构造带 40 场景与四类交付双问题的受管 JEV 分类请求。"""
    jev_instr = instructions.get(
        "classify-jev",
        "结合会话识别本轮二级场景；非业务闲聊选择SC-39。",
    )
    deliv_instr = instructions.get(
        "deliverable-intent",
        "识别本轮经营问题期望的交付形式（问答、数据分析、看板、经营报告或澄清）。",
    )
    return DecisionInput(
        state={"messages": [message.model_dump() for message in value.messages]},
        questions={
            "scene": DecisionQuestion(
                type="choice",
                instructions=jev_instr,
                criteria=cast(Any, scene_criteria(scenes_data)),
            ),
            "deliverable": DecisionQuestion(
                type="choice",
                instructions=deliv_instr,
                criteria=cast(Any, dict(DELIVERABLE_CHOICES)),
            ),
        },
    )


def managed_flash_input(
    value: GenerateInput,
    *,
    scenes_data: dict[str, Any],
    instructions: dict[str, str],
) -> GenerateInput:
    """构造受管 Flash 分类请求（严格校验 scene_id 与 deliverable 两项枚举）。"""
    scenes = scene_criteria(scenes_data)
    schema = ManagedScenePrediction.model_json_schema()
    schema["properties"]["scene_id"]["enum"] = list(scenes)
    schema["properties"]["deliverable"]["enum"] = list(DELIVERABLE_CHOICES)
    base_instr = instructions.get(
        "classify-flash-managed",
        instructions.get(
            "classify-flash",
            "你是Compass意图分类器，从场景目录选择 scene_id 并判断 deliverable。",
        ),
    )
    deliv_note = instructions.get("deliverable-intent", "")
    system_text = (
        f"{base_instr.strip()}\n\n{deliv_note.strip()}\n\n"
        f"交付形式枚举：{json.dumps(DELIVERABLE_CHOICES, ensure_ascii=False)}\n"
        f"场景目录：{json.dumps(scenes, ensure_ascii=False)}"
    )
    return GenerateInput(
        messages=[
            ChatMessage(role="system", content=system_text),
            ChatMessage(
                role="user",
                content=json.dumps(
                    [message.model_dump() for message in value.messages], ensure_ascii=False
                ),
            ),
        ],
        output_format="schema",
        output_schema=schema,
        max_tokens=512,
    )


def default_deliverable_for_scene(scene_id: str, question: str = "") -> DeliverableType:
    """当分类器仅给出 scene_id 时，按场景响应模式、任务语义与用户明确交付诉求确定性推导。"""
    try:
        intent = intent_for_scene(scene_id)
        features = features_for(intent)
    except ModelError:
        return "clarify"

    if features.response_mode == "clarify":
        return "clarify"
    if features.response_mode in {"restricted", "handoff"} or scene_id == "SC-39":
        return "existing"

    lower = question.casefold()
    # 明确要求可下载报告/周报/月报 -> 经营报告优先（分析后生成报告以报告交付）
    if any(
        kw in lower for kw in ("周报", "月报", "经营报告", "分析报告", "可下载", "markdown", "报告")
    ):
        return "business_report"
    # 明确要求看板/仪表盘/dashboard -> 看板交付（区分为一次性简图 vs 持久看板）
    if any(kw in lower for kw in ("看板", "仪表盘", "dashboard", "概览页")):
        return "dashboard"
    if any(
        kw in lower
        for kw in (
            "对比",
            "归因",
            "拆解",
            "趋势",
            "原因",
            "变化最大",
            "贡献",
            "差额",
            "csv",
            "导出",
        )
    ):
        return "data_analysis"
    if any(kw in lower for kw in ("多少", "怎么定义", "口径", "区别", "核对", "是什么")):
        return "business_qa"

    # 按场景默认任务类型兜底
    if scene_id in {"SC-25"}:
        return "dashboard"
    if scene_id in {"SC-26", "SC-27"}:
        return "business_report"
    if features.difficulty in {"L2", "L3"}:
        return "data_analysis"
    return "business_qa"


def task_for_deliverable(deliverable: DeliverableType) -> TaskType:
    """将二元交付意图映射为四类任务键之一（clarify/existing 归口 business_qa）。"""
    if deliverable in {"business_qa", "data_analysis", "dashboard", "business_report"}:
        return cast(TaskType, deliverable)
    return "business_qa"


def from_managed_jev(response: Any, *, question: str = "") -> tuple[Intent, DeliveryIntent] | None:
    """解析受管 JEV 分类结果；若仅可靠判定了 scene，则用规则补齐 deliverable。"""
    if response.status != "completed" or not response.answers:
        return None
    if "scene" not in response.answers:
        return None
    scene_ans = response.answers["scene"]
    probs = scene_ans.probabilities
    if scene_ans.type != "choice" or not probs or scene_ans.choice not in probs:
        return None
    ranked = sorted(probs, key=lambda label: probs[label], reverse=True)
    probability = probs[ranked[0]]
    margin = probability - probs[ranked[1]] if len(ranked) > 1 else probability
    if (
        scene_ans.choice != ranked[0]
        or probability < POLICY.intent_probability
        or margin < POLICY.intent_margin
    ):
        return None
    try:
        intent = intent_for_scene(scene_ans.choice)
    except ModelError:
        return None

    deliverable: DeliverableType = default_deliverable_for_scene(intent.scene_id, question)
    deliv_ans = response.answers.get("deliverable")
    if (
        deliv_ans is not None
        and deliv_ans.type == "choice"
        and deliv_ans.choice in DELIVERABLE_CHOICES
    ):
        # 若词典本身要求澄清/受限/转交/闲聊，保持词典响应模式优先
        features = features_for(intent)
        if features.response_mode == "business" and intent.scene_id != "SC-39":
            deliverable = deliv_ans.choice  # type: ignore[assignment]
    return intent, DeliveryIntent(scene_id=intent.scene_id, deliverable=deliverable)


def from_managed_flash(response: Any, *, question: str = "") -> tuple[Intent, DeliveryIntent]:
    """解析受管 Flash 结构化输出，校验 scene_id 与 deliverable 均在合法枚举内。"""
    if response.status != "completed":
        raise ModelError("intent_unavailable", 503)
    try:
        parsed = ManagedScenePrediction.model_validate_json(response.text)
        intent = intent_for_scene(parsed.scene_id)
    except ValueError as exc:
        raise ModelError("intent_invalid", 503) from exc

    features = features_for(intent)
    if features.response_mode == "clarify":
        deliverable: DeliverableType = "clarify"
    elif features.response_mode in {"restricted", "handoff"} or intent.scene_id == "SC-39":
        deliverable = "existing"
    else:
        deliverable = parsed.deliverable
        if deliverable == "existing":
            deliverable = default_deliverable_for_scene(intent.scene_id, question)
    return intent, DeliveryIntent(scene_id=intent.scene_id, deliverable=deliverable)


def mode_prompt_from_instructions(
    instructions: dict[str, str],
    *,
    response_mode: str,
    off_topic: bool,
) -> str:
    """从已发布 instructions.json 提取对应分流模式提示词。"""
    if off_topic:
        return instructions.get("off-topic", "")
    return instructions.get(response_mode, instructions.get("business", ""))
