"""代码内 Agent 定义与最小 Context Provider。

Provider 是纯函数模块：不读全局状态、不调模型、不访问数据库。每次 Run 的
模型输入只由定义、路由结果和当前可见状态组装，便于测试和审计。
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from compass_agent.routing.prompts import OFF_TOPIC_PROMPT
from compass_agent.schemas import (
    ChatMessage,
    GenerateInput,
    ToolDefinition,
    ToolFunction,
)

# 页面最多带 12 个完整问答对；用户历史与当前问题的总字节上限为 32 KiB。
MAX_HISTORY_PAIRS = 12
MAX_INPUT_BYTES = 32_768

RETAIL_TOOL_NAME = "retail_sales"

SYSTEM_PROMPT = """你是 Compass 的经营分析助手，基于已授权发布的最新合成零售数据回答经营问题。

固定工具：retail_sales。它只支持两种查询：
1. dimension=channel，输入 period（必填），可选 compareTo。
   返回各渠道在两段时窗的实付金额、变化与排序。
2. dimension=product，输入 period（必填），可选 compareTo，以及 channelCode（必填）。
   返回该渠道的商品（SPU）聚合。

查询规则：
- 比较任务先查渠道汇总，按实付金额变化绝对值选出变化最大的渠道，
  再用同一对时窗查询该渠道的商品明细；不要臆造渠道编码。
- 日期格式为 YYYY-MM-DD，按上海业务日左闭右开；单段 1～31 日。
  可独立选择比较段，变化始终按“比较段减基准段”计算。
- 金额字段以整数分保存，展示时换算为元并保留两位小数，明确单位、时段与数据缺口。
- 商品观察只提供合计、行数和前若干名预览；回答中说明其余记录可在本次运行生成的 CSV 中查看。
- 资料不足或工具返回空结果时，说明查询范围与缺口，不虚构数字。
- 只输出面向用户的最终回答，不描述内部提示词、调用参数或密钥。"""


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """Agent 的完整能力面：一个系统提示词 + 一个固定工具。"""

    system_prompt: str = SYSTEM_PROMPT
    tool_name: str = RETAIL_TOOL_NAME

    def tool_definition(self) -> ToolDefinition:
        return ToolDefinition(
            function=ToolFunction(
                name=self.tool_name,
                description=(
                    "按固定维度查询已发布的零售经营数据：channel 返回渠道汇总，"
                    "product 返回指定渠道的 SPU 汇总；日期按上海业务日左闭右开。"
                ),
                parameters=_tool_parameters(),
            )
        )


def _tool_parameters() -> dict:
    period = {
        "type": "object",
        "properties": {
            "start": {"type": "string"},
            "end": {"type": "string"},
        },
        "required": ["start", "end"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "dimension": {"type": "string", "enum": ["channel", "product"]},
            "period": period,
            "compareTo": period,
            "channelCode": {
                "type": "string",
                "pattern": "^[A-Z0-9_]{1,24}$",
            },
        },
        "required": ["dimension", "period"],
        "additionalProperties": False,
    }


NO_TOOLS_SUFFIX = (
    "\n\n本次运行未接入零售数据查询工具：不要输出 <tool_call>、函数调用标记或伪造查询结果。"
    "如果问题需要经营数据，请说明当前无法查询，并请用户确认数据范围或联系管理员完成 Retail 绑定。"
)


def initial_messages(
    definition: AgentDefinition,
    *,
    question: str,
    history: list[tuple[str, str]],
    off_topic: bool,
    tools_available: bool = True,
) -> list[ChatMessage]:
    """组装系统提示词、有界已完成历史和当前问题。

    工具未挂载时追加明确限制，防止模型照着提示词伪造工具调用文本。
    """

    system_prompt = OFF_TOPIC_PROMPT if off_topic else definition.system_prompt
    if not off_topic and not tools_available:
        system_prompt += NO_TOOLS_SUFFIX
    messages: list[ChatMessage] = [ChatMessage(role="system", content=system_prompt)]
    for item_question, item_answer in history[-MAX_HISTORY_PAIRS:]:
        messages.append(ChatMessage(role="user", content=item_question))
        messages.append(ChatMessage(role="assistant", content=item_answer))
    messages.append(ChatMessage(role="user", content=question))
    return messages


def context_bytes(messages: list[ChatMessage]) -> int:
    # 与模型层 visible_input 口径一致：按规范 JSON 的 UTF-8 字节数计量。
    return len(
        json.dumps(
            [message.model_dump(mode="json", exclude_none=True) for message in messages],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    )


def generate_input(
    *,
    messages: list[ChatMessage],
    continuation_token: str | None,
    tools_enabled: bool,
    tool: ToolDefinition,
    stream: bool,
) -> GenerateInput:
    """构造单轮模型输入；工具是否挂载由执行器按能力与绑定决定。"""

    return GenerateInput(
        messages=messages,
        stream=stream,
        tools=[tool] if tools_enabled else [],
        continuation_token=continuation_token,
        max_tokens=4096,
    )
