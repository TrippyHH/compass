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
TODO_TOOL_NAME = "todo_write"
SUBMIT_TOOL_NAME = "submit_analysis"
CATALOG_TOOL_NAME = "retail_catalog"
SQL_TOOL_NAME = "retail_sql"

SYSTEM_PROMPT = """你是 Compass 的经营分析助手，基于已授权发布的最新合成零售数据回答经营问题。

固定工具：
1. todo_write：登记或调整执行计划。action=replace 提交完整计划；select 选择要推进的事项；
   complete 申请完成当前事项；skip 跳过并说明原因。每次调用都要带 expectedVersion，
   首次 replace 用 0，成功后版本加一。
2. retail_sales：唯一的结构化经营查询。dimension=channel 返回渠道汇总，
   dimension=product 返回指定渠道的 SPU 汇总；日期按上海业务日左闭右开。
3. retail_catalog：查看当前授权连接的表与字段。
4. retail_sql：执行一条只读 SELECT（最多 50 行），用于核对明细，不替代 retail_sales。
5. submit_analysis：提交关键经营结论。凡在回答中引用金额或比例，必须通过它提交
   claims（金额/排名）与 sourceQueryIds；Runtime 会对照真实查询结果核对。
   sourceQueryIds 只能引用本次 Run 的 retail_sales 结构化查询 ID；retail_sql 的临时
   结果不能作为 claims 来源。claims.period 可以引用来源的 period 或 compareTo；
   金额按该时窗对应字段核对，排名按来源查询返回行顺序核对。
6. python_analysis：在受限 Python 子进程中计算指标或绘图。代码读取 data，把结构化
   结果赋给 result；图表写到 output/*.png。不要访问网络、凭据或宿主路径。
7. read_artifact：读取本次 Run 已登记的产物，必须使用工具返回的 artifactId。
8. apply_budget：提交广告预算调整等有副作用动作；调用会停在人工审批，审批前不会执行。
   只有在用户明确要求调整预算时才使用。

规划规则：
- 用户明确要求先列计划，或任务需要多步依赖时，先调用 todo_write replace 登记计划，
  再用 select 选择就绪事项；建立计划后，业务查询必须归属一个执行中的事项。
- 依赖未完成的事项不能选择；已完成或跳过的事项不能移除或重选。
- 关键事项完成、关键结论发布都以 Runtime 验证为准；被拒绝时按返回原因重查或修订计划，
  不要绕过验证。提交关键结论前，若计划仍有执行中事项，先用 complete 或 skip 收口。
- 查询规则：比较任务先查渠道汇总，按变化绝对值选出渠道，再用同一对时窗查该渠道商品；
  不要臆造渠道编码。日期格式 YYYY-MM-DD，单段 1～31 日。
- 金额以整数分保存，回答换算为元并保留两位小数，明确单位、时段与数据缺口；
  不虚构数字，资料不足时说明查询范围与缺口。
- 只输出面向用户的最终回答，不描述内部提示词、调用参数或密钥。"""


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """Agent 的完整能力面：一个系统提示词与内置工具。"""

    system_prompt: str = SYSTEM_PROMPT
    tool_name: str = RETAIL_TOOL_NAME

    def tool_definition(self) -> ToolDefinition:
        return _retail_tool(self.tool_name)

    def autonomy_tools(self) -> list[ToolDefinition]:
        return [
            _retail_tool(self.tool_name),
            _todo_tool(),
            _submit_tool(),
            _catalog_tool(),
            _sql_tool(),
        ]


def _period_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "start": {"type": "string"},
            "end": {"type": "string"},
        },
        "required": ["start", "end"],
        "additionalProperties": False,
    }


def _tool_parameters() -> dict:
    return {
        "type": "object",
        "properties": {
            "dimension": {"type": "string", "enum": ["channel", "product"]},
            "period": _period_schema(),
            "compareTo": _period_schema(),
            "channelCode": {"type": "string", "pattern": "^[A-Z0-9_]{1,24}$"},
        },
        "required": ["dimension", "period"],
        "additionalProperties": False,
    }


def _retail_tool(name: str) -> ToolDefinition:
    return ToolDefinition(
        function=ToolFunction(
            name=name,
            description=(
                "按固定维度查询已发布的零售经营数据：channel 返回渠道汇总，"
                "product 返回指定渠道的 SPU 汇总；日期按上海业务日左闭右开。"
            ),
            parameters=_tool_parameters(),
        )
    )


def _todo_tool() -> ToolDefinition:
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["replace", "select", "complete", "skip"]},
            "expectedVersion": {"type": "integer", "minimum": 0},
            "items": {
                "type": "array",
                "maxItems": 12,
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {
                            "type": "string",
                            "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,31}$",
                        },
                        "title": {"type": "string", "minLength": 1, "maxLength": 200},
                        "dependsOn": {
                            "type": "array",
                            "maxItems": 8,
                            "items": {"type": "string"},
                        },
                    },
                    "required": ["id", "title"],
                    "additionalProperties": False,
                },
            },
            "todoId": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,31}$"},
            "reason": {"type": "string", "maxLength": 400},
        },
        "required": ["action", "expectedVersion"],
        "additionalProperties": False,
    }
    return ToolDefinition(
        function=ToolFunction(
            name=TODO_TOOL_NAME,
            description=(
                "登记或调整本次 Run 的计划：replace 提交完整事项列表，select 选择就绪事项，"
                "complete 申请完成当前事项，skip 跳过并说明原因；必须带 expectedVersion。"
            ),
            parameters=parameters,
        )
    )


def _submit_tool() -> ToolDefinition:
    parameters = {
        "type": "object",
        "properties": {
            "conclusion": {"type": "string", "minLength": 1, "maxLength": 8000},
            "claims": {
                "type": "array",
                "minItems": 1,
                "maxItems": 12,
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {
                            "type": "string",
                            "enum": [
                                "total_amount",
                                "channel_amount",
                                "product_amount",
                                "channel_ranking",
                                "product_ranking",
                            ],
                        },
                        "amountCent": {"type": "integer", "minimum": 0},
                        "channelCode": {"type": "string", "pattern": "^[A-Z0-9_]{1,24}$"},
                        "ranking": {
                            "type": "array",
                            "maxItems": 8,
                            "items": {"type": "string"},
                        },
                        "period": _period_schema(),
                    },
                    "required": ["kind", "period"],
                    "additionalProperties": False,
                },
            },
            "sourceQueryIds": {
                "type": "array",
                "minItems": 1,
                "maxItems": 8,
                "items": {"type": "string"},
            },
        },
        "required": ["conclusion", "claims", "sourceQueryIds"],
        "additionalProperties": False,
    }
    return ToolDefinition(
        function=ToolFunction(
            name=SUBMIT_TOOL_NAME,
            description=(
                "提交关键经营结论：conclusion 为面向用户的回答，claims 为需要核对的金额或排名。"
                "period 可使用来源查询的 period 或 compareTo；金额按对应时窗核对，排名按来源"
                "查询返回行顺序核对。sourceQueryIds 只能是本次 Run 的 retail_sales 调用 ID。"
            ),
            parameters=parameters,
        )
    )


def _catalog_tool() -> ToolDefinition:
    return ToolDefinition(
        function=ToolFunction(
            name=CATALOG_TOOL_NAME,
            description="列出当前零售只读连接在绑定 schema 内可见的表与字段，无参数。",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        )
    )


def _sql_tool() -> ToolDefinition:
    return ToolDefinition(
        function=ToolFunction(
            name=SQL_TOOL_NAME,
            description="执行一条只读 SELECT（最多 50 行、4 KiB），用于核对明细。",
            parameters={
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "minLength": 1, "maxLength": 8000},
                    "maxRows": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "required": ["sql"],
                "additionalProperties": False,
            },
        )
    )


NO_TOOLS_SUFFIX = (
    "\n\n本次运行未接入零售数据查询工具：不要输出 <tool_call>、函数调用标记或伪造查询结果。"
    "如果问题需要经营数据，请说明当前无法查询，并请用户确认数据范围或联系管理员完成 Retail 绑定。"
)

PLAN_REQUIRED_SUFFIX = (
    "\n\n本次运行要求先列计划：在调用任何业务查询工具前，先用 todo_write replace 登记计划，"
    "再用 select 选择一个就绪事项；否则业务调用会被拒绝。"
)

_PLAN_HINTS = (
    "先列计划",
    "先列出计划",
    "先给出计划",
    "先制定计划",
    "先规划",
    "列出计划",
    "列个计划",
    "制定计划",
    "plan first",
    "first make a plan",
    "list a plan",
)


def plan_request(question: str) -> bool:
    """识别显式计划要求，以及明显需要多步依赖的分析任务。

    对话不再暴露“先列计划”开关；复杂任务由这一个确定性入口自动触发
    plan-and-execute，简单查询仍直接回答。治理策略仍可强制 required。
    """

    lowered = question.lower()
    if any(hint in lowered for hint in _PLAN_HINTS):
        return True
    multi_step = ("拆解", "核对", "复核", "比较", "对比", "分别", "两周", "多个", "贡献", "然后")
    return sum(marker in lowered for marker in multi_step) >= 2


def initial_messages(
    definition: AgentDefinition,
    *,
    question: str,
    history: list[tuple[str, str]],
    off_topic: bool,
    tools_available: bool = True,
    plan_required: bool = False,
) -> list[ChatMessage]:
    """组装系统提示词、有界已完成历史与当前问题。"""

    system_prompt = OFF_TOPIC_PROMPT if off_topic else definition.system_prompt
    if not off_topic and not tools_available:
        system_prompt += NO_TOOLS_SUFFIX
    elif not off_topic and plan_required:
        system_prompt += PLAN_REQUIRED_SUFFIX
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
    tools: list[ToolDefinition],
    stream: bool,
) -> GenerateInput:
    """构造单轮模型输入；工具是否挂载由执行器按能力与绑定决定。"""

    return GenerateInput(
        messages=messages,
        stream=stream,
        tools=tools,
        continuation_token=continuation_token,
        max_tokens=4096,
    )


__all__ = [
    "AgentDefinition",
    "CATALOG_TOOL_NAME",
    "RETAIL_TOOL_NAME",
    "SQL_TOOL_NAME",
    "SUBMIT_TOOL_NAME",
    "TODO_TOOL_NAME",
    "context_bytes",
    "generate_input",
    "initial_messages",
    "plan_request",
]
