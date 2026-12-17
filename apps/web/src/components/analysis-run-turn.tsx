"use client";

import { useEffect, useId, useRef, useState } from "react";
import { ChevronDown, Database, Download, FileSpreadsheet, Sparkles } from "lucide-react";
import type {
  AnalysisFileView,
  AnalysisRunScope,
  AnalysisStepView,
  AnalysisToolParams,
  AnalysisToolView,
  AnalysisTurnView,
} from "@/client/analysis-run";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { CallTrace } from "@/features/models/call-trace";

import { UiExecutionTree } from "./ui/execution-tree";
import { WorkflowSaveCard } from "./workflow-save-card";

type ReadyFile = Extract<AnalysisFileView, { status: "ready" }>;

const runErrors: Record<string, string> = {
  workflow_unavailable: "当前工作区或模型无法启动工作流。",
  workflow_failed: "工作流未通过校验或缺少所需的数据。",
  model_failed: "模型调用失败，本轮分析未完成。",
  model_incomplete: "模型返回结果不完整，本轮分析未完成。",
  model_unavailable: "所选模型当前不可用，请重新选择后再试。",
  run_timeout: "本轮分析已超时，请缩小问题范围后重试。",
  context_limit: "当前对话上下文过长，请新建对话后重试。",
  step_limit: "本轮已达到最大分析轮数，未能形成有效结论。",
  internal_error: "Agent 执行遇到异常，请稍后重试。",
};

const toolErrors: Record<string, string> = {
  unknown_tool: "模型请求了未开放的工具。",
  invalid_parameters: "查询参数不符合当前数据范围。",
  retail_unavailable: "当前工作区未开放 Retail 查询。",
  retail_query_failed: "Retail 查询失败。",
  database_query_failed: "SQL 查询失败，请检查表名、字段和查询权限。",
  retail_query_timeout: "Retail 查询超时。",
  result_limit: "查询结果超过本轮限制。",
};

function runState(turn: AnalysisTurnView) {
  if (turn.terminal?.status === "completed") return { label: "已完成", tone: "success" as const };
  if (turn.terminal?.status === "waiting")
    return { label: "等待人工决策", tone: "waiting" as const };
  if (turn.terminal?.status === "failed") return { label: "执行失败", tone: "error" as const };
  if (turn.terminal?.status === "canceled") return { label: "已终止", tone: "neutral" as const };
  if (turn.terminal?.status === "cleanup_unconfirmed")
    return { label: "终止清理失败", tone: "error" as const };
  if (turn.phase === "interrupted" && turn.acknowledgedTerminalStatus)
    return { label: "终态结果流不完整", tone: "error" as const };
  if (turn.phase === "interrupted")
    return turn.stopState === "idle"
      ? { label: "连接中断", tone: "error" as const }
      : { label: "终止结果待确认", tone: "waiting" as const };
  if (turn.stopState === "unconfirmed")
    return { label: "终止请求未确认", tone: "waiting" as const };
  if (turn.stopState === "already_terminal")
    return { label: "已结束，等待结果", tone: "waiting" as const };
  if (turn.stopState !== "idle") return { label: "正在终止", tone: "waiting" as const };
  return { label: "执行中", tone: "active" as const };
}

function toolState(tool: AnalysisToolView) {
  switch (tool.status) {
    case "running":
      return { label: "执行中", tone: "active" as const };
    case "ok":
      return { label: "成功", tone: "success" as const };
    case "empty":
      return { label: "无数据", tone: "neutral" as const };
    case "error":
      return { label: "失败", tone: "error" as const };
    case "canceled":
      return { label: "已终止", tone: "neutral" as const };
    case "incomplete":
      return { label: "结果待确认", tone: "waiting" as const };
  }
}

function dateRange(period: { start: string; end: string }) {
  return `${period.start} 至 ${period.end}`;
}

function toolTitle(tool: AnalysisToolView) {
  if (tool.toolKind === "database_query") return "数据库查询";
  if (!tool.params) return "校验工具调用";
  return tool.params.dimension === "channel"
    ? "比较渠道实付金额"
    : `查询 ${tool.params.channelCode} 渠道商品明细`;
}

function paramsRows(params: AnalysisToolParams) {
  if (!params) return [["参数", "未通过校验"]] as const;
  return [
    ["时段", dateRange(params.period)],
    ...(params.compareTo ? [["对比时段", dateRange(params.compareTo)]] : []),
    ["维度", params.dimension === "channel" ? "渠道" : "商品"],
    ...(params.dimension === "product" ? [["渠道", params.channelCode]] : []),
  ];
}

function resultText(tool: AnalysisToolView) {
  if (tool.status === "running") return "查询正在执行。";
  if (tool.status === "ok") return `返回 ${tool.rowCount ?? 0} 条记录。`;
  if (tool.status === "empty") return "查询成功，没有匹配记录。";
  if (tool.status === "error") {
    if (tool.toolKind === "database_query" && tool.errorCode === "invalid_parameters")
      return "请使用当前连接可访问的表，并提交一条受支持的只读 SELECT。";
    return toolErrors[tool.errorCode ?? ""] ?? "工具调用失败。";
  }
  if (tool.status === "canceled") return "本次调用已停止。";
  return "尚未确认本次调用结果。";
}

function ToolCard({ tool, step }: { tool: AnalysisToolView; step: AnalysisStepView }) {
  const state = toolState(tool);
  return (
    <details className="analysis-tool-card" open={tool.status === "running" || undefined}>
      <summary>
        <span className="analysis-tool-icon">
          <Database size={18} aria-hidden="true" />
        </span>
        <span className="analysis-tool-title">
          <strong>{toolTitle(tool)}</strong>
          <small>第 {step.stepIndex} 轮 · Retail 查询</small>
        </span>
        <span className="analysis-status-chip" data-tone={state.tone}>
          {state.label}
        </span>
        <ChevronDown className="analysis-tool-caret" size={16} aria-hidden="true" />
      </summary>
      <dl className="analysis-tool-data">
        {paramsRows(tool.params).map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
        <div>
          <dt>结果</dt>
          <dd>{resultText(tool)}</dd>
        </div>
        <div>
          <dt>调用编号</dt>
          <dd>
            <code>{tool.toolCallId}</code>
          </dd>
        </div>
      </dl>
    </details>
  );
}

const autonomyReasons: Record<string, string> = {
  max_steps: "已达到本轮模型步骤上限。",
  max_tool_calls: "已达到本轮工具调用上限。",
  token_budget: "剩余 Token 额度不足以执行下一次模型调用。",
  cost_budget: "剩余费用额度不足以执行下一次模型调用。",
  deadline: "本轮已达到总时限。",
  execution_timeout: "当前模型调用或零售查询超过执行时限。",
  model_budget_unavailable: "所选模型没有可用的预算档案，请联系平台管理员。",
  repeated_query: "同一范围的查询已达到尝试次数上限。",
  consecutive_failures: "连续多次执行或核验失败。",
  no_progress: "连续多次尝试未取得新的已验证结果。",
  evidence_conflict: "同一查询范围出现冲突，请核对数据后再发起分析。",
  usage_bound_violation: "模型回执超出预算档案的上界，请核对配置后再试。",
  unverified_answer: "当前结果未完成核验。",
};

function displayCent(value: string): string {
  const cents = BigInt(value);
  const absolute = cents < 0n ? -cents : cents;
  return `${cents < 0n ? "-" : ""}${(absolute / 100n).toLocaleString("zh-CN")}.${String(absolute % 100n).padStart(2, "0")} 元`;
}

function TurnNotice({ turn }: { turn: AnalysisTurnView }) {
  let title = "";
  let detail = "";
  let tone: "neutral" | "waiting" | "error" = "neutral";
  if (turn.terminal?.status === "failed") {
    title = turn.autonomy?.outcome === "human_required" ? "需要人工核对" : "本轮分析未完成";
    detail =
      (turn.autonomy && autonomyReasons[turn.autonomy.reason]) ??
      runErrors[turn.terminal.errorCode] ??
      "本轮分析执行失败。";
    tone = "error";
  } else if (turn.terminal?.status === "canceled") {
    title = "任务已终止";
    detail = "服务端已确认在途工作退出和资源清理。已完成的工具过程仍可查看。";
  } else if (turn.terminal?.status === "cleanup_unconfirmed") {
    title = "终止清理失败";
    detail = "任务已停止派发后续步骤，但服务端未能确认全部执行资源已完成清理。";
    tone = "error";
  } else if (turn.errorMessage) {
    title = turn.acknowledgedTerminalStatus
      ? "服务端终态已确认，但结果流不完整"
      : turn.stopState === "idle"
        ? "运行连接已中断"
        : "终止结果待确认";
    detail = turn.errorMessage;
    tone = turn.stopState === "idle" || turn.acknowledgedTerminalStatus ? "error" : "waiting";
  }
  if (!title) return null;
  return (
    <section className="analysis-run-notice" data-tone={tone} role="status">
      <strong>{title}</strong>
      <p>{detail}</p>
      {turn.terminal?.status === "failed" && Boolean(turn.autonomy?.partial.length) && (
        <ul aria-label="已验证的部分结果">
          {turn.autonomy?.partial.map((item) => (
            <li key={item.queryId}>
              {item.dimension === "channel" ? "渠道汇总" : `商品拆分 · ${item.channelCode}`}
              {" · "} {item.period.start} 至 {item.period.end}（不含）实付{" "}
              {displayCent(item.paidCent)}
              {item.compareTo && item.comparePaidCent !== null && (
                <>
                  ，比较期 {item.compareTo.start} 至 {item.compareTo.end}（不含）实付{" "}
                  {displayCent(item.comparePaidCent)}
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function AnalysisFileCard({ file, onDownload }: { file: ReadyFile; onDownload: () => void }) {
  return (
    <div className="analysis-file-card">
      <span className="analysis-file-icon">
        <FileSpreadsheet size={19} aria-hidden="true" />
      </span>
      <span className="analysis-file-name">
        <strong>{file.filename}</strong>
        <small>
          CSV · {file.rowCount} 条记录 · {Math.max(1, Math.ceil(file.byteLength / 1024))} KiB
        </small>
      </span>
      <button type="button" className="analysis-file-download" onClick={onDownload}>
        <Download size={17} aria-hidden="true" />
        下载
      </button>
    </div>
  );
}

export function AnalysisRunTurn({
  turn,
  onDownload,
  scope,
  pluginHref,
  onSaved,
}: {
  turn: AnalysisTurnView;
  onDownload: (file: ReadyFile) => void;
  scope?: AnalysisRunScope;
  pluginHref?: string;
  onSaved: (assetId: string) => void;
}) {
  const processId = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const process = useRef<HTMLDivElement>(null);
  const collapsedRun = useRef<string | undefined>(undefined);
  const [expanded, setExpanded] = useState(true);
  const processSteps = turn.steps.filter((step) => step.tools.length > 0);
  const modelOnlySteps = turn.steps.filter((step) => step.tools.length === 0);
  const hasProcess = processSteps.length > 0 || Boolean(turn.execution?.length);
  const saveDraft = turn.workflow?.find((item) => item.key === "save_offer")?.detail;
  const state = runState(turn);

  useEffect(() => {
    const runId = turn.runId;
    if (
      !hasProcess ||
      !runId ||
      turn.terminal?.status !== "completed" ||
      collapsedRun.current === runId
    )
      return;
    collapsedRun.current = runId;
    if (process.current?.contains(document.activeElement)) toggle.current?.focus();
    setExpanded(false);
  }, [hasProcess, turn.runId, turn.terminal?.status]);

  const completed = turn.terminal?.status === "completed" ? turn.terminal : undefined;
  const readyFile = completed?.file.status === "ready" ? completed.file : undefined;

  return (
    <article className="model-chat-turn" data-run-id={turn.runId}>
      <p className="model-chat-question">{turn.question}</p>
      <div className="model-chat-answer analysis-run-answer">
        <header className="analysis-run-header">
          <span className="analysis-run-icon">
            <Sparkles size={18} aria-hidden="true" />
          </span>
          <strong>Compass</strong>
          <span className="analysis-run-model">{turn.modelLabel}</span>
          <span className="analysis-status-chip" data-tone={state.tone} role="status">
            {state.label}
          </span>
        </header>

        {hasProcess && (
          <section className="analysis-process">
            <button
              ref={toggle}
              type="button"
              className="analysis-process-toggle"
              aria-expanded={expanded}
              aria-controls={processId}
              onClick={() => setExpanded((value) => !value)}
            >
              <ChevronDown size={17} aria-hidden="true" />
              <span>分析过程</span>
              <small>{processSteps.length} 轮工具调用</small>
            </button>
            <div ref={process} id={processId} className="analysis-process-body" hidden={!expanded}>
              {turn.execution?.length ? (
                <>
                  {turn.workflow
                    ?.filter((item) => item.key === "reused" && item.asset)
                    .map((item) => (
                      <p key={item.key}>
                        已复用「{item.asset?.name}」· v{item.asset?.definitionVersion}
                      </p>
                    ))}
                  <UiExecutionTree nodes={turn.execution} active={turn.phase === "running"} />
                </>
              ) : null}
              {processSteps.map((step) => (
                <section className="analysis-step" key={step.stepId}>
                  <header>
                    <strong>第 {step.stepIndex} 轮</strong>
                    <span>模型调用 {step.modelCallId}</span>
                  </header>
                  <CallTrace
                    callId={step.modelCallId}
                    traceId={turn.traceId}
                    traceSampled={turn.traceSampled}
                  />
                  {step.tools.map((tool) => (
                    <ToolCard key={tool.toolCallId} tool={tool} step={step} />
                  ))}
                </section>
              ))}
            </div>
          </section>
        )}

        {completed && (
          <section className="analysis-final-answer" aria-label="最终回答">
            <h3>最终回答</h3>
            <div className="model-prose">
              <Markdown remarkPlugins={[remarkGfm]}>{completed.finalAnswer}</Markdown>
            </div>
            {readyFile && (
              <AnalysisFileCard file={readyFile} onDownload={() => onDownload(readyFile)} />
            )}
            {completed.file.status === "unavailable" && (
              <p className="analysis-file-warning" role="status">
                {completed.file.code === "file_limit"
                  ? "CSV 超过本轮交付限制，分析结论已保留。"
                  : "CSV 生成失败，分析结论已保留。"}
              </p>
            )}
          </section>
        )}

        {turn.terminal?.status === "waiting" && (
          <section className="analysis-final-answer" aria-label="等待人工决策">
            <h3>等待人工决策</h3>
            <p>广告预算调整提案 · {displayCent(turn.terminal.proposal.deltaCent)}</p>
            <p>提案编号 {turn.terminal.proposal.proposalId}</p>
            <p>{turn.terminal.proposal.summary}</p>
          </section>
        )}
        {completed && saveDraft && scope && (
          <WorkflowSaveCard
            key={saveDraft}
            draftId={saveDraft}
            scope={scope}
            pluginHref={pluginHref}
            onSaved={onSaved}
          />
        )}
        {modelOnlySteps.length > 0 && (
          <section className="analysis-model-steps" aria-label="模型调用信息">
            {modelOnlySteps.map((step) => (
              <div className="analysis-model-step" key={step.stepId}>
                <span>第 {step.stepIndex} 轮模型调用</span>
                <CallTrace
                  callId={step.modelCallId}
                  traceId={turn.traceId}
                  traceSampled={turn.traceSampled}
                />
              </div>
            ))}
          </section>
        )}

        <TurnNotice turn={turn} />
      </div>
    </article>
  );
}
