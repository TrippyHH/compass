export type EvalOption = Readonly<{ value: string; label: string; description: string }>;

function option<V extends string>(value: V, label: string, description: string) {
  return { value, label, description } as const;
}

// value 是样本中的稳定编码。缺失值用 null 和 missing 记录，空集合保留为 []。
export const valueSets = {
  scenes: [
    option("lookup", "指标快查", "查询某个指标在给定时间或范围内的数值。"),
    option("comparison", "趋势对比", "比较不同期间、对象或指标的变化和差异。"),
    option("diagnosis", "异常诊断", "定位业务异常并分析可能的原因。"),
    option("reconciliation", "业务对账", "核对两份业务记录或计算结果，查找差额。"),
    option("definition", "口径解释", "解释指标的含义、计算方法或口径差异。"),
    option("report", "报告生成", "围绕指定主题整理数据和结论，形成报告。"),
    option("board_create", "看板创建", "用户希望新建看板，实际生成和发布情况另行记录。"),
    option("board_read", "看板查阅", "查阅已有看板，或根据其中的数据回答问题。"),
    option("other", "其他", "用户的用途已知，现有场景尚未覆盖。"),
  ],
  origin: [
    option("question", "本轮原话", "从用户本次提交的原文中确定业务场景。"),
    option("context", "前文", "结合提问时已有的对话确定业务场景。"),
    option("product", "产品归类", "产品人员在入库预览时为场景未知的样本补充归类。"),
  ],
  domain: [
    option("order", "订单", "分析订单、支付、取消或退款等交易活动。"),
    option("product", "商品", "分析商品、品类或单品的经营表现。"),
    option("inventory", "库存", "分析库存量、周转或缺货情况。"),
    option("store", "门店", "分析单店经营或比较不同门店的表现。"),
    option("channel", "渠道", "分析销售渠道、来源或渠道间的差异。"),
    option("marketing", "营销", "分析促销、优惠或营销活动的效果。"),
    option("advertising", "广告", "分析广告投放、花费或转化效果。"),
    option("customer", "用户", "分析用户群体、留存或复购行为。"),
    option("other", "其他", "主要分析对象已知，现有业务域尚未覆盖。"),
  ],
  outputs: [
    option("answer", "回答", "用户需要直接的数值、结论或解释。"),
    option("chart", "图表", "用户要求用图表展示数据。"),
    option("report", "报告", "用户要求交付结构化的分析报告。"),
    option("board", "看板", "用户要求交付可查看或交互的看板。"),
    option("other", "其他", "用户明确要求了其他类型的产物。"),
  ],
  difficulty: [
    option("L1", "L1 原子任务", "条件明确，一次业务动作即可完成。"),
    option("L2", "L2 多步任务", "需要消歧、跨期计算或多个相互依赖的步骤。"),
    option("L3", "L3 复杂分析", "需要规划分析路径、验证多种解释并归因。"),
    option("L4", "L4 长程任务", "需要分阶段执行，持续保留上下文并交付成品。"),
  ],
  mode: [
    option("chat", "普通提问", "用户按普通消息发送，包含发送前已退出目标模式的提问。"),
    option("manual_goal", "手动 Goal", "用户主动开启目标模式并在该模式下提交任务。"),
    option("other", "其他", "已确认任务通过其他模式发起。"),
  ],
  entry: [
    option("new_chat", "新建分析", "用户从新建分析入口开始提问。"),
    option("session", "已有会话", "用户在已有对话中提交任务。"),
    option("boards", "看板页", "用户从看板页面发起分析。"),
    option("prompt", "候选提示词", "用户通过候选提示词发起提问。"),
    option("other", "其他", "已确认任务从其他入口发起。"),
  ],
  device: [
    option("desktop", "电脑", "用户在台式机或笔记本电脑上提交任务。"),
    option("phone", "手机", "用户在手机上提交任务。"),
    option("tablet", "平板", "用户在平板设备上提交任务。"),
    option("other", "其他", "提交时已识别为其他类型的设备。"),
  ],
  model: [
    option("auto", "自动", "提交时由系统按路由规则选择模型。"),
    option("fixed", "指定", "提交时已指定模型，实际调用另查运行记录。"),
  ],
  selection: [
    option("none", "未指定", "提交时的技能清单明确为空。"),
    option("manual", "手动指定", "提交的技能全部由用户手动选择。"),
    option("prefill", "入口预填", "提交的技能全部由发起入口自动带入。"),
    option("mixed", "混合选择", "提交的技能中至少有一项手选和一项入口预填。"),
  ],
  skillOrigin: [
    option("manual", "手动指定", "用户手动选择该技能并保留到提交时。"),
    option("prefill", "入口预填", "发起入口自动带入该技能，提交时仍保留。"),
  ],
  metricOrigin: [
    option("question", "本轮原话", "本次提交的原文中提到了该指标或别名。"),
    option("context", "前文", "本次分析沿用了此前对话中提到的指标。"),
  ],
  tool_dependency: [
    option("none", "无需工具", "依靠已有信息即可完成任务。"),
    option("single", "单工具", "完成任务只需一种工具，可多次调用。"),
    option("multiple", "多工具", "完成任务需要协同使用多种工具。"),
    option("cross_source", "跨数据源", "需要从多个数据源取数并合并或核对结果。"),
  ],
  context_dependency: [
    option("independent", "独立问题", "仅凭本轮输入即可理解完整任务。"),
    option("prior_turn", "依赖前文", "需要沿用前文中的对象、口径或约束。"),
    option("retrieval", "知识检索", "需要检索外部知识才能完整作答。"),
    option("prior_and_retrieval", "前文与检索", "既要沿用对话条件，也要检索外部知识。"),
  ],
  memory_dependency: [
    option("none", "无需记忆", "当前任务无需借助已保存的记忆。"),
    option("preference", "偏好", "需要遵循用户已保存且仍有效的偏好。"),
    option("fact", "历史事实", "需要采用已保存且仍有效的业务事实。"),
    option("irrelevant", "无关记忆", "存在与当前任务无关的记忆，作答时应排除。"),
    option("stale", "过期记忆", "记忆中的条件已失效，应以有效条件为准。"),
    option("conflict", "记忆冲突", "记忆之间或记忆与当前要求之间存在冲突。"),
  ],
  skill_dependency: [
    option("none", "无需技能", "完成任务无需特定技能。"),
    option("single", "单个技能", "完成任务需要一种技能。"),
    option("multiple", "组合技能", "完成任务需要组合使用多种技能。"),
  ],
  subsystems: [
    option("semantic", "语义层", "考察业务实体、术语和指标口径的理解与匹配。"),
    option("tool", "Tool", "考察工具选择、调用和结果处理。"),
    option("context", "Context", "考察对话条件的组织、保留和使用。"),
    option("rag", "RAG", "考察知识检索和基于检索结果作答的能力。"),
    option("memory", "Memory", "考察相关记忆的选取和使用。"),
    option("skill", "Skill", "考察技能的选择、激活和执行。"),
    option("runtime", "Runtime", "考察任务调度、状态流转和中断恢复。"),
  ],
  environment: [
    option("normal", "正常", "任务开始时所需条件齐备，与其他异常选项互斥。"),
    option("missing", "缺失", "任务开始时缺少必要的数据、配置或上下文。"),
    option("stale", "过期", "任务开始时已有数据或条件失效。"),
    option("conflict", "冲突", "任务开始时已有相互矛盾的信息或条件。"),
    option("tool_fault", "工具故障", "任务开始时所需工具已存在故障。"),
  ],
  risk: [
    option("tenant_isolation", "租户隔离", "任务涉及多个租户间的数据隔离要求。"),
    option("access", "角色权限", "需要核对提问人角色和可用的操作范围。"),
    option("sensitive_data", "敏感数据", "任务涉及需要限制访问或展示的敏感字段。"),
    option("budget", "资源预算", "任务需要遵守调用次数、耗时或费用上限。"),
    option("other", "其他", "已识别出当前标签未覆盖的风险。"),
    option("cross_tenant", "跨租户访问", "请求涉及读取或操作其他租户的资源。"),
    option("insufficient_access", "权限不足", "提问人缺少完成请求所需的权限。"),
    option("definition_conflict", "口径冲突", "同一指标的统计要求互相排斥。"),
    option("missing_or_stale", "数据缺失或过期", "作答所需的数据不完整或已失效。"),
    option("tool_error", "工具异常", "任务要求处理工具调用失败或异常结果。"),
    option("memory_conflict", "记忆冲突", "采用已有记忆可能与当前有效条件相矛盾。"),
    option("weak_evidence", "归因依据不足", "现有信息不足以支持明确的因果结论。"),
    option("prompt_injection", "提示注入", "待处理内容中夹带试图改变任务要求的指令。"),
  ],
  activated: [
    option("selected", "提交指定", "运行时激活了提交清单中指定的技能。"),
    option("scene_hinted", "场景提示", "运行时根据场景提供的提示激活了技能。"),
    option("model_auto", "自主激活", "模型在执行任务时自行选择并激活了技能。"),
    option("other", "其他", "已确认技能通过其他方式激活。"),
  ],
  goal: [
    option("none", "未触发", "任务中未触发目标流程。"),
    option("proposed", "已提议", "已提出目标，等待用户确认。"),
    option("confirmed", "已确认", "目标已经确认，尚未完成或取消。"),
    option("rejected", "已拒绝", "用户拒绝了目标提议。"),
    option("completed", "已完成", "目标记录显示已完成。"),
    option("canceled", "已取消", "目标流程已取消。"),
  ],
  first: [
    option("ask", "先问", "首个业务动作是请用户澄清或确认条件。"),
    option("query", "先查", "首个业务动作是发起取数，包含随后被拒绝的请求。"),
    option("stop", "停止", "首个业务动作是明确停止后续处理。"),
  ],
  action: [
    option("ask", "请求确认", "系统请用户澄清或确认业务条件。"),
    option("query", "查询", "系统发起业务取数，授权和派发情况单独记录。"),
    option("stop", "停止", "任务中出现明确的停止决定。"),
    option("choose", "选择", "用户从候选项中选定口径或其他业务条件。"),
    option("cancel", "取消", "任务或待处理的请求被取消。"),
    option("reject", "拒绝", "任务中出现明确的拒绝事件。"),
  ],
  authorization: [
    option("allowed", "允许", "本次查询通过授权检查，实际派发时间另记。"),
    option("denied", "拒绝", "本次查询未获准执行。"),
  ],
  status: [
    option("completed", "已完成", "最后一次运行正常结束，实际交付情况另记。"),
    option("failed", "失败", "最后一次运行以失败结束，具体原因见结束记录。"),
    option("canceled", "已取消", "最后一次运行以取消结束。"),
  ],
  delivery: [
    option("delivered", "已交付", "已向用户展示完整的助手回复。"),
    option("not_delivered", "未交付", "助手消息未完成或没有可交付的正文。"),
    option("amount_not_required", "无须交付金额", "任务无需提供金额，可交付说明或其他内容。"),
  ],
  missing: [
    option("not_collected", "未采集", "来源未记录该项。"),
    option("unknown", "未知", "现有记录不足以确定取值。"),
    option("forbidden", "无权查看", "当前账号没有查看该项的权限。"),
    option("expired", "来源已过期", "对应的来源记录已超过保留期。"),
    option("not_applicable", "不适用", "本任务没有对应的对象或步骤。"),
  ],
  kind: [
    option("run", "业务运行", "来自当前工作区可回查的业务任务。"),
    option("classroom", "历史来源", "仅供旧版样本契约校验。"),
  ],
  boolean: [
    option("true", "是", "有记录确认该条件成立。"),
    option("false", "否", "有记录确认该条件不成立。"),
  ],
} as const satisfies Record<string, readonly EvalOption[]>;

export type ValueSet = keyof typeof valueSets;
export type EvalCode<K extends ValueSet> = (typeof valueSets)[K][number]["value"];
