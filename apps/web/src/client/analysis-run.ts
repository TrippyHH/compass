import type {
  AnalysisCancelAck,
  AnalysisFile,
  BudgetView,
  PlanView,
  ProductRow,
  RunEvent,
  RunPacket,
  RunResult,
  VerificationLayer,
  VerifiedClaimView,
  WorkflowSaveOfferView,
  WorkflowUseView,
} from "../contracts/analysis-run";

// 页面侧 Run 状态机：只由 SSE 事件与取消回执推进，不在组件里散落判断。
export type RunPhase =
  | "starting"
  | "running"
  | "stopping"
  | "completed"
  | "failed"
  | "canceled"
  | "cleanup_unconfirmed"
  | "handoff"
  | "waiting";

export type RunToolView = {
  id: string;
  name: string;
  stepId: string;
  summary: string;
  status: "running" | "ok" | "empty" | "error";
  errorCode?: string | null;
  arguments?: string;
  preview?: string;
};

export type RunVerificationView = {
  target: "step" | "conclusion";
  status: "ok" | "failed";
  layer: VerificationLayer | null;
  reason: string;
  reasonCode?: string | null;
};

export type RunCancelState = "idle" | "accepted" | "already_terminal" | "failed";

export type RunExecutionNodeView = {
  id: string;
  parentId: string | null;
  kind: "model" | "narration" | "tool" | "workflow" | "skill" | "subagent" | "group";
  status:
    | "preparing"
    | "running"
    | "completed"
    | "empty"
    | "failed"
    | "canceled"
    | "waiting"
    | "incomplete";
  title: string;
  summary: string;
  startedAtMs: number;
  endedAtMs: number | null;
  workflowMode?: "generated" | "reused" | "fixed" | null;
  workflowName?: string | null;
  workflowVersion?: number | null;
  subagentName?: string | null;
  scheduling?: "sequential" | "parallel" | null;
  dependsOn: string[];
  preview: string;
};

export type RunTurnState = {
  requestId: string;
  runId: string | null;
  lastSeq: number;
  phase: RunPhase;
  steps: number;
  tools: RunToolView[];
  finalAnswer: string | null;
  finalAnswerStarted: boolean;
  file: AnalysisFile | null;
  result: RunResult | null;
  plan: PlanView | null;
  planMode: "auto" | "required";
  budget: BudgetView | null;
  products: ProductRow[];
  verified: VerifiedClaimView[];
  verification: RunVerificationView | null;
  execution: RunExecutionNodeView[];
  workflow: WorkflowUseView | null;
  draft: WorkflowSaveOfferView | null;
  startedAt: number;
  finishedAt: number | null;
  stopIntent: boolean;
  cancel: RunCancelState;
  notice: string;
  errorText: string;
};

/** 新建一个“正在创建”的 Run 视图；runId 在首包到达后才写入。 */
export function beginRun(requestId: string, startedAt: number = Date.now()): RunTurnState {
  return {
    requestId,
    runId: null,
    lastSeq: 0,
    phase: "starting",
    steps: 0,
    tools: [],
    finalAnswer: null,
    finalAnswerStarted: false,
    file: null,
    result: null,
    plan: null,
    planMode: "auto",
    budget: null,
    products: [],
    verified: [],
    verification: null,
    execution: [],
    workflow: null,
    draft: null,
    startedAt,
    finishedAt: null,
    stopIntent: false,
    cancel: "idle",
    notice: "",
    errorText: "",
  };
}

/** 把内部阶段映射为页面状态文案。 */
export function runStatusLabel(phase: RunPhase): string {
  switch (phase) {
    case "starting":
    case "running":
      return "正在分析";
    case "stopping":
      return "正在终止";
    case "completed":
      return "已完成";
    case "failed":
      return "失败";
    case "canceled":
      return "已终止";
    case "cleanup_unconfirmed":
      return "终止结果待确认";
    case "handoff":
      return "需要人工处理";
    case "waiting":
      return "等待人工决策";
  }
}

/** 用户点击停止后立即进入“正在终止”，但保留已收到的工具卡与计划。 */
export function markStopping(state: RunTurnState): RunTurnState {
  if (
    state.phase === "completed" ||
    state.phase === "failed" ||
    state.phase === "handoff" ||
    state.phase === "waiting"
  )
    return state;
  return {
    ...state,
    stopIntent: true,
    phase: "stopping",
    notice: state.notice || "正在终止本次分析…",
  };
}

/** 应用取消回执：已结束时不再改动终态，已受理则等待原流收口。 */
export function applyCancelAck(state: RunTurnState, ack: AnalysisCancelAck): RunTurnState {
  if (ack.status === "already_terminal")
    return { ...state, cancel: "already_terminal", notice: "本次分析已结束。" };
  return {
    ...state,
    cancel: "accepted",
    phase: "stopping",
    notice: "已受理终止，正在清理执行资源…",
  };
}

/** 终止请求本身失败：提示可重试，但原进度流仍决定最终结果。 */
export function markCancelFailed(state: RunTurnState): RunTurnState {
  return { ...state, cancel: "failed", notice: "终止请求未确认，原进度仍会决定最终结果。" };
}

/** 归并一个已通过 BFF 校验的 Run 事件；同一 tool_call_id 原地更新卡片。 */
export function applyRunEvent(state: RunTurnState, packet: RunPacket): RunTurnState {
  // 保存最后确认游标，断线续接时从下一条已提交事件开始读取。
  state = { ...state, lastSeq: packet.seq };
  const event = packet.event;
  const runId = state.runId ?? packet.run_id;
  if (event.type === "run.started") {
    return {
      ...state,
      runId,
      planMode: event.plan_mode ?? "auto",
      phase: state.phase === "starting" ? "running" : state.phase,
    };
  }
  if (event.type === "step.started") {
    return { ...state, runId, steps: Math.max(state.steps, event.index) };
  }
  if (event.type === "finalAnswer.started") {
    return { ...state, runId, finalAnswerStarted: true };
  }
  if (event.type === "plan.updated") {
    // 拒绝时服务端携带上一个有效计划；首包拒绝可能没有计划。
    return { ...state, runId, plan: event.plan ?? state.plan };
  }
  if (event.type === "verification.finished") {
    return {
      ...state,
      runId,
      verification: {
        target: event.target,
        status: event.status,
        layer: event.layer ?? null,
        reason: event.reason,
        reasonCode: event.reason_code ?? null,
      },
    };
  }
  if (event.type === "budget.updated") {
    return { ...state, runId, budget: event.budget };
  }
  if (event.type === "execution.node") {
    const node: RunExecutionNodeView = {
      id: event.id,
      parentId: event.parent_id ?? null,
      kind: event.kind,
      status: event.status,
      title: event.title,
      summary: event.summary,
      startedAtMs: event.started_at_ms,
      endedAtMs: event.ended_at_ms ?? null,
      workflowMode: event.workflow?.mode ?? null,
      workflowName: event.workflow?.name ?? null,
      workflowVersion: event.workflow?.definition_version ?? null,
      subagentName: event.subagent?.name ?? null,
      scheduling: event.scheduling?.mode ?? null,
      dependsOn: event.depends_on ?? [],
      preview: event.preview ?? "",
    };
    const index = state.execution.findIndex((item) => item.id === event.id);
    const execution =
      index < 0
        ? [...state.execution, node]
        : state.execution.map((item, position) => (position === index ? node : item));
    return { ...state, runId, execution };
  }
  if (event.type === "tool.started") {
    const next: RunToolView = {
      id: event.tool_call_id,
      name: event.tool_name,
      stepId: event.step_id,
      summary: event.summary,
      status: "running",
      arguments: event.arguments,
    };
    const index = state.tools.findIndex((tool) => tool.id === event.tool_call_id);
    const tools =
      index < 0
        ? [...state.tools, next]
        : state.tools.map((tool, position) => (position === index ? { ...tool, ...next } : tool));
    return { ...state, runId, tools };
  }
  if (event.type === "tool.finished") {
    const tools = state.tools.map((tool) =>
      tool.id === event.tool_call_id
        ? {
            ...tool,
            status: event.status,
            summary: event.summary || tool.summary,
            errorCode: event.error_code ?? null,
            preview: event.preview ?? "",
          }
        : tool,
    );
    return { ...state, runId, tools };
  }
  return finishRun(state, runId, event.result);
}

export function resumeRun(state: RunTurnState): RunTurnState {
  return {
    ...state,
    phase: "running",
    result: state.result?.status === "waiting" ? null : state.result,
    finishedAt: null,
    errorText: "",
    notice: "正在重新连接…",
  };
}

/** 应用唯一终态；非成功终态要收口仍显示为进行中的工具卡。 */
function finishRun(state: RunTurnState, runId: string, result: RunResult): RunTurnState {
  const runningTools = state.tools.map((tool) =>
    tool.status === "running" && result.status !== "completed"
      ? { ...tool, status: "error" as const, summary: "本轮已结束，查询未完成。" }
      : tool,
  );
  const finishedAt = Date.now();
  if (result.status === "completed") {
    return {
      ...state,
      runId,
      phase: "completed",
      tools: runningTools,
      finalAnswer: result.final_answer,
      file: result.file,
      result,
      plan: result.plan ?? state.plan,
      budget: result.budget ?? state.budget,
      products: result.products ?? [],
      verified: result.verified ?? [],
      workflow: result.workflow ?? null,
      draft: result.draft ?? null,
      finishedAt,
      notice: "",
    };
  }
  if (result.status === "waiting") {
    return {
      ...state,
      runId,
      phase: "waiting",
      tools: runningTools,
      result,
      file: null,
      finishedAt,
      notice: result.message || "等待人工决策",
    };
  }
  if (result.status === "handoff") {
    return {
      ...state,
      runId,
      phase: "handoff",
      tools: runningTools,
      result,
      plan: result.plan ?? state.plan,
      budget: result.budget ?? state.budget,
      file: null,
      finishedAt,
      notice: result.message || "验证结果需要人工介入，控制权已交还调用方。",
    };
  }
  if (result.status === "failed") {
    return {
      ...state,
      runId,
      phase: "failed",
      tools: runningTools,
      result,
      plan: result.plan ?? state.plan,
      budget: result.budget ?? state.budget,
      file: null,
      finishedAt,
      notice: "",
    };
  }
  return {
    ...state,
    runId,
    phase: result.status,
    tools: runningTools,
    file: null,
    result,
    finishedAt,
    notice: result.status === "cleanup_unconfirmed" ? "执行资源清理未确认，请联系管理员核对。" : "",
  };
}

/** 连接/契约失败：结束加载，保留已收到过程并标记未完成。 */
export function failRun(state: RunTurnState, message: string): RunTurnState {
  return {
    ...state,
    phase: "failed",
    notice: "",
    tools: state.tools.map((tool) =>
      tool.status === "running"
        ? { ...tool, status: "error" as const, summary: "连接中断，查询未完成。" }
        : tool,
    ),
    result: null,
    finishedAt: Date.now(),
    errorText: message,
  };
}

/** 运行中按整秒显示已用时间；终态后冻结。 */
export function elapsedSeconds(state: RunTurnState, now: number = Date.now()): number {
  const end = state.finishedAt ?? now;
  return Math.max(0, Math.floor((end - state.startedAt) / 1000));
}

const ERROR_LABELS: Record<string, string> = {
  model_authentication_failed: "模型认证失败，请检查 API Key 与接入权限。",
  model_rate_limited: "调用过于频繁，请稍后重试。",
  model_timeout: "模型调用超时，本次分析未完成。",
  model_unavailable: "当前模型已不可用，请重新选择。",
  model_unavailable_upstream: "模型供应商暂时不可用，请稍后重试。",
  model_request_rejected: "模型供应商拒绝了本次请求。",
  stream_interrupted: "模型输出未完成，本次分析未提交。",
  output_truncated: "模型输出被截断，本次分析未提交。",
  model_refused: "模型拒绝了本次请求。",
  empty_output: "模型没有返回有效回答。",
  invalid_tool_arguments: "模型返回的工具调用不完整。",
  provider_protocol_error: "模型返回了无法识别的响应。",
  capability_not_supported: "当前模型不支持本任务要求的能力，请更换模型。",
  route_binding_missing: "当前没有满足任务要求的可用模型。",
  intent_unavailable: "意图识别暂时不可用，请稍后重试。",
  intent_invalid: "意图识别结果无效，请调整问题后重试。",
  context_limit: "当前对话超出上下文上限，请新建对话后重试。",
  step_limit: "本次分析超过最大轮次，已停止。",
  run_timeout: "本次分析已超过执行期限。",
  execution_timeout: "单次模型或工具执行超时，本次分析已停止。",
  tool_unavailable: "当前运行未绑定零售数据源。",
  unknown_tool: "模型请求了未定义的工具，已拒绝执行。",
  invalid_arguments: "工具参数格式无效，已拒绝执行。",
  invalid_period: "查询时窗无效或超出允许范围。",
  invalid_dimension: "查询维度不受支持。",
  invalid_channel_code: "渠道编码无效。",
  identity_rejected: "零售数据只读身份校验失败。",
  query_failed: "零售数据查询失败，请稍后重试。",
  result_limit: "查询结果超过导出上限。",
  record_write_failed: "调用结果可能已产生，请按运行编号核对。",
  internal_error: "本次分析未能完成，请稍后重试。",
  response_too_large: "本次回答超过长度上限，未提交结果。",
  step_budget_exhausted: "本次分析达到轮次上限，已停止。",
  tool_budget_exhausted: "本次分析达到工具调用上限，已停止。",
  token_budget_exhausted: "本次分析达到 Token 上限，已停止。",
  cost_budget_exhausted: "本次分析达到费用上限，已停止。",
  consecutive_failures: "连续执行失败，本次分析已停止。",
  repeated_call: "检测到重复调用，本次分析已停止。",
  no_progress: "连续多步没有进展，本次分析已停止。",
  unverified_conclusion: "关键结论未通过核验，本次分析未提交结果。",
  manual_review: "本次分析需要人工介入，控制权已交还调用方。",
  invalid_sql: "只允许执行一条只读 SELECT。",
  retail_unavailable: "当前工作区没有可用的零售只读连接。",
};

/** 把安全错误码转换为中文提示，未知码回退到服务端安全消息。 */
export function runErrorText(result: RunResult | null): string {
  if (!result) return "";
  if (result.status === "completed") return "";
  if (result.status === "canceled")
    return result.reason === "disconnect" ? "连接已断开，本次分析已终止。" : "本次分析已终止。";
  if (result.status === "cleanup_unconfirmed") return "执行资源清理未确认，本次结果待确认。";
  if (result.status === "handoff")
    return result.message || "本次分析需要人工介入，控制权已交还调用方。";
  if (result.status === "waiting") return "";
  return ERROR_LABELS[result.error_code] || result.message || "本次分析未能完成，请稍后重试。";
}

export type { RunEvent };
