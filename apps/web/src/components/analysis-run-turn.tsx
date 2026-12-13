"use client";
import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  Check,
  CircleDashed,
  Download,
  FileSpreadsheet,
  Loader2,
} from "lucide-react";
import type { AnalysisFile } from "@/contracts/analysis-run";
import {
  elapsedSeconds,
  runErrorText,
  runStatusLabel,
  type RunToolView,
  type RunTurnState,
} from "@/client/analysis-run";
import { CopyValue } from "./ui/copy-value";
import { WorkflowSaveCard } from "./workflow-save-card";
import type { RunExecutionNodeView } from "@/client/analysis-run";

// 工具卡状态文案；卡片只按 tool_call_id 更新，不重新排序。
const TOOL_STATUS: Record<RunToolView["status"], string> = {
  running: "查询中",
  ok: "已完成",
  empty: "无数据",
  error: "查询失败",
};

const TOOL_LABEL: Record<string, string> = {
  retail_sales: "零售查询",
  retail_catalog: "授权目录",
  retail_sql: "临时查数",
  todo_write: "更新计划",
  submit_analysis: "关键结论",
  python_analysis: "Python 分析",
  read_artifact: "读取产物",
  apply_budget: "预算动作",
};

function ToolIcon({ status }: { status: RunToolView["status"] }) {
  if (status === "running") return <Loader2 size={14} className="spin" aria-hidden />;
  if (status === "ok") return <Check size={14} aria-hidden />;
  if (status === "error") return <AlertTriangle size={14} aria-hidden />;
  return <CircleDashed size={14} aria-hidden />;
}

function formatCents(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return (value / 100).toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

/** 已确认回答按字符渐进呈现；完整文本同时提供给读屏。 */
function useProgressiveAnswer(answer: string | null): { text: string; complete: boolean } {
  const [reveal, setReveal] = useState<{ value: string | null; count: number }>({
    value: answer,
    count: answer ? Math.min(120, answer.length) : 0,
  });
  // 新回答到达时在渲染期重置展示进度，避免 effect 内同步 setState。
  if (reveal.value !== answer) {
    setReveal({ value: answer, count: answer ? Math.min(120, answer.length) : 0 });
  }
  const complete = !answer || reveal.count >= answer.length;
  useEffect(() => {
    if (complete || !answer) return;
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      const timer = window.setTimeout(() => setReveal({ value: answer, count: answer.length }), 0);
      return () => window.clearTimeout(timer);
    }
    const timer = window.setInterval(() => {
      setReveal((current) =>
        current.value === answer
          ? { value: answer, count: Math.min(answer.length, current.count + 90) }
          : current,
      );
    }, 24);
    return () => window.clearInterval(timer);
  }, [answer, complete]);
  return { text: answer ? answer.slice(0, reveal.count) : "", complete };
}

export function AnalysisRunTurn({
  state,
  alias,
  traceId,
  tenantId,
  workspaceId,
  onDownload,
  onDecision,
  onReconnect,
}: {
  state: RunTurnState;
  alias: string;
  traceId?: string | null;
  tenantId: string;
  workspaceId: string;
  onDownload: (file: Extract<AnalysisFile, { status: "ready" }>) => void;
  onDecision?: (runId: string, waitId: string, decision: "approve" | "reject") => Promise<void>;
  onReconnect?: () => void;
}) {
  // 过程区默认展开；收到首个完整成功终态时自动折叠一次，之后由用户控制。
  const [open, setOpen] = useState(true);
  const [now, setNow] = useState(() => Date.now());
  const [deciding, setDeciding] = useState(false);
  const [decisionError, setDecisionError] = useState("");
  const toggle = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const collapsed = useRef(false);
  const error = state.errorText || runErrorText(state.result);
  const readyFile = state.file?.status === "ready" ? state.file : null;
  const running = ["starting", "running", "stopping"].includes(state.phase);
  const workflowLabel =
    state.workflow?.mode === "reused"
      ? `已复用「${state.workflow.name ?? "工作流"}」v${state.workflow.definition_version ?? 1}`
      : state.workflow?.mode === "generated"
        ? "本次生成工作流"
        : state.workflow?.mode === "fixed"
          ? `固定流程 · ${state.workflow.name ?? ""}`
          : "";
  const answer = useProgressiveAnswer(state.finalAnswer);
  const seconds = elapsedSeconds(state, now);

  async function decide(runId: string, waitId: string, decision: "approve" | "reject") {
    if (!onDecision || deciding) return;
    setDeciding(true);
    setDecisionError("");
    try {
      await onDecision(runId, waitId, decision);
    } catch (cause) {
      setDecisionError(cause instanceof Error ? cause.message : "提交失败，请重试。");
    } finally {
      setDeciding(false);
    }
  }
  const handoff = state.result?.status === "handoff" ? state.result : null;
  const waiting = state.result?.status === "waiting" ? state.result : null;
  const artifacts = state.result?.status === "completed" ? (state.result.artifacts ?? []) : [];

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [running]);

  // 自动折叠只发生一次；若焦点正在被隐藏的内容里，先把焦点移回切换按钮。
  useEffect(() => {
    if (
      (!state.finalAnswerStarted && (state.phase !== "completed" || !state.finalAnswer)) ||
      collapsed.current
    )
      return;
    collapsed.current = true;
    if (content.current?.contains(document.activeElement)) toggle.current?.focus();
    setOpen(false);
  }, [state.finalAnswerStarted, state.phase, state.finalAnswer]);

  return (
    <article className="chat-message assistant analysis-run" aria-busy={running}>
      <header>
        <span className="model-badge">{alias}</span>
        <span className="muted">{runStatusLabel(state.phase)}</span>
        {workflowLabel && <span className="muted workflow-badge">{workflowLabel}</span>}
        {state.finishedAt && <span className="muted">用时 {seconds} 秒</span>}
        <span className="visually-hidden" role="status">
          {runStatusLabel(state.phase)}
        </span>
      </header>

      {running && (
        <p className="chat-classification muted analysis-narration">
          {state.phase === "stopping"
            ? "正在停止后续派发并清理执行资源…"
            : state.steps
              ? `分析进行中，已推进 ${state.steps} 步，用时 ${seconds} 秒。`
              : "正在创建分析任务…"}
        </p>
      )}

      {state.verification?.status === "failed" && running && (
        <p className="muted analysis-verification">
          核验未通过（{state.verification.layer ?? "rule"}）：{state.verification.reason}
        </p>
      )}

      {state.execution.length > 0 && <ExecutionTree nodes={state.execution} />}

      {state.tools.length > 0 && (
        <section className="analysis-process">
          {/* 原生 button 支持 Enter/空格；aria-expanded 暴露当前展开状态。 */}
          <button
            ref={toggle}
            type="button"
            className="analysis-process-toggle"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
          >
            <span aria-hidden>{open ? "▾" : "▸"}</span> 分析过程
            <small className="muted">
              {state.tools.length} 次动作 · 用时 {seconds} 秒 · {runStatusLabel(state.phase)}
            </small>
          </button>
          {open && (
            <div ref={content} className="analysis-process-body">
              <ol className="tool-list">
                {state.tools.map((tool) => (
                  <li key={tool.id} className="tool-card" data-status={tool.status}>
                    <details>
                      <summary>
                        <span className="tool-status">
                          <ToolIcon status={tool.status} />
                          {TOOL_STATUS[tool.status]}
                        </span>
                        <span className="tool-name">{TOOL_LABEL[tool.name] ?? tool.name}</span>
                        <span className="tool-summary">{tool.summary}</span>
                        {tool.errorCode && <small className="tool-error">{tool.errorCode}</small>}
                      </summary>
                      <div className="tool-detail">
                        {tool.arguments && (
                          <div>
                            <span className="muted">入参</span>
                            <pre>{tool.arguments}</pre>
                          </div>
                        )}
                        {tool.preview && (
                          <div>
                            <span className="muted">结果预览</span>
                            <pre>{tool.preview}</pre>
                          </div>
                        )}
                        {!tool.arguments && !tool.preview && (
                          <p className="muted">这次动作没有可展示的入参或结果预览。</p>
                        )}
                      </div>
                    </details>
                  </li>
                ))}
              </ol>
            </div>
          )}
        </section>
      )}

      {/* 最终回答单独以 Markdown 渲染；skipHtml 保证原始 HTML 不会被执行。 */}
      {state.finalAnswer && (
        <div className="analysis-answer markdown-body">
          <div aria-hidden={!answer.complete}>
            <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml>
              {answer.text}
            </ReactMarkdown>
          </div>
          {!answer.complete && <span className="visually-hidden">{state.finalAnswer}</span>}
        </div>
      )}

      {waiting?.approval && (
        <section className="budget-waiting approval-waiting" aria-label="等待工具审批">
          <header>
            <strong>等待人工批准：{waiting.approval.tool_name}</strong>
            <span className="status-pill">等待人工决策</span>
          </header>
          <p>副作用级别：{waiting.approval.effect}；执行器尚未派发该工具。</p>
          {waiting.approval.arguments_preview && (
            <pre className="approval-preview">{waiting.approval.arguments_preview}</pre>
          )}
          <small className="muted">
            审批编号 {waiting.approval.approval_id} · {waiting.approval.reason}
          </small>
          {onDecision && (
            <div className="actions">
              <button
                type="button"
                disabled={deciding}
                onClick={() => void decide(waiting.run_id, waiting.wait_id, "approve")}
              >
                批准并继续
              </button>
              <button
                type="button"
                className="secondary"
                disabled={deciding}
                onClick={() => void decide(waiting.run_id, waiting.wait_id, "reject")}
              >
                拒绝
              </button>
            </div>
          )}
          {decisionError && <p className="notice">{decisionError}</p>}
        </section>
      )}

      {waiting?.proposal && (
        <section className="budget-waiting" aria-label="等待人工决策">
          <header>
            <strong>{waiting.proposal.title}</strong>
            <span className="status-pill">等待人工决策</span>
          </header>
          <p>
            候选调整额：
            {(waiting.proposal.adjustment_cent / 100).toLocaleString("zh-CN", {
              minimumFractionDigits: 2,
            })}{" "}
            元 · 上限 {(waiting.proposal.max_adjustment_cent / 100).toLocaleString("zh-CN")} 元
          </p>
          <p className="muted">{waiting.proposal.evidence_summary}</p>
          <small className="muted">
            提案编号 {waiting.proposal.proposal_id} · 渠道 {waiting.proposal.channel_code} ·
            本课不会写入实际预算
          </small>
          {onDecision && (
            <div className="actions">
              <button
                type="button"
                disabled={deciding}
                onClick={() => void decide(waiting.run_id, waiting.wait_id, "approve")}
              >
                批准并继续
              </button>
              <button
                type="button"
                className="secondary"
                disabled={deciding}
                onClick={() => void decide(waiting.run_id, waiting.wait_id, "reject")}
              >
                拒绝
              </button>
            </div>
          )}
          {decisionError && <p className="notice">{decisionError}</p>}
        </section>
      )}

      {artifacts.length > 0 && (
        <section className="analysis-artifacts" aria-label="分析产物">
          <h3>分析产物</h3>
          <div className="artifact-grid">
            {artifacts.map((artifact) => (
              <figure key={artifact.artifact_id}>
                {artifact.media_type === "image/png" && artifact.content_base64 ? (
                  // Data URL 只来自已校验的本次 Run 产物，不执行脚本或远程 URL。
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={`data:${artifact.media_type};base64,${artifact.content_base64}`}
                    alt={artifact.name}
                  />
                ) : (
                  <div className="artifact-placeholder" aria-hidden />
                )}
                <figcaption>
                  {artifact.name} · {(artifact.size / 1024).toFixed(1)} KiB ·{" "}
                  <code>{artifact.sha256.slice(0, 12)}</code>
                </figcaption>
              </figure>
            ))}
          </div>
        </section>
      )}

      {state.products.length > 0 && (
        <section className="product-contribution" aria-label="商品贡献明细">
          <h3>商品贡献</h3>
          <div className="product-table-scroll">
            <table>
              <thead>
                <tr>
                  <th scope="col">商品</th>
                  <th scope="col">SPU 编码</th>
                  <th scope="col">实付（元）</th>
                  <th scope="col">较基准段</th>
                </tr>
              </thead>
              <tbody>
                {state.products.map((product) => (
                  <tr key={`${product.channel_code}-${product.spu_code}`}>
                    <td>{product.name}</td>
                    <td>
                      <code>{product.spu_code}</code>
                    </td>
                    <td>{formatCents(product.paid_cent)}</td>
                    <td>{formatCents(product.delta_cent)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {handoff && (
        <section className="analysis-handoff" aria-label="人工处理">
          <p>{handoff.message || "本次分析需要人工介入。"}</p>
          {(handoff.verified_steps?.length ?? 0) > 0 && (
            <ul>
              {handoff.verified_steps?.map((step) => (
                <li key={step.todo_id}>
                  <Check size={13} aria-hidden /> {step.title}
                  {step.summary ? `：${step.summary}` : ""}
                </li>
              ))}
            </ul>
          )}
          {handoff.partial_answer && <p className="muted">已有草案：{handoff.partial_answer}</p>}
        </section>
      )}

      {/* 只有成功终态携带的 ready 文件才生成下载入口。 */}
      {readyFile && (
        <div className="file-card">
          <FileSpreadsheet size={18} aria-hidden />
          <span>
            <strong>{readyFile.name}</strong>
            <small className="muted">
              {readyFile.media_type === "text/csv" ? "CSV" : readyFile.media_type} ·{" "}
              {Math.max(1, Math.round(readyFile.size / 1024))} KB
            </small>
          </span>
          <button
            type="button"
            className="secondary compact"
            onClick={() => onDownload(readyFile)}
            aria-label={`下载 ${readyFile.name}`}
          >
            <Download size={14} /> 下载
          </button>
        </div>
      )}
      {state.file?.status === "unavailable" && (
        <p className="muted file-unavailable">
          本次没有可下载文件
          {state.file.reason === "export_too_large"
            ? "：导出内容超过 128 KiB 或 200 行上限。"
            : state.file.reason === "export_failed"
              ? "：文件生成失败。"
              : "：未查询到商品明细。"}
        </p>
      )}

      {error && (
        <p role="alert" className="error">
          {error}
          {state.runId && !state.result && onReconnect && (
            <button
              type="button"
              className="secondary compact"
              onClick={onReconnect}
              disabled={running}
            >
              重新连接
            </button>
          )}
        </p>
      )}
      {state.draft && state.phase === "completed" && (
        <WorkflowSaveCard
          draftId={state.draft.draft_id}
          tenantId={tenantId}
          workspaceId={workspaceId}
          onSaved={() => undefined}
        />
      )}
      {state.notice && <p className="notice">{state.notice}</p>}
      {state.phase === "stopping" && <p className="muted">正在终止，保留已收到的工具过程。</p>}

      <details className="chat-details">
        <summary>调用信息</summary>
        <dl className="chat-routing">
          <div>
            <dt>运行编号</dt>
            <dd>
              {state.runId ? (
                <>
                  <span className="mono selection-value">{state.runId}</span>{" "}
                  <CopyValue value={state.runId} name="复制运行编号" label="复制" />
                </>
              ) : (
                "尚未分配"
              )}
            </dd>
          </div>
          <div>
            <dt>请求编号</dt>
            <dd>
              <span className="mono selection-value">{state.requestId}</span>{" "}
              <CopyValue value={state.requestId} name="复制请求编号" label="复制" />
            </dd>
          </div>
          <div>
            <dt>观测编号</dt>
            <dd>
              {traceId ? (
                <>
                  <span className="mono selection-value">{traceId}</span>{" "}
                  <CopyValue value={traceId} name="复制观测编号" label="复制" />
                </>
              ) : (
                "未启用"
              )}
            </dd>
          </div>
          {state.budget && (
            <div>
              <dt>执行预算</dt>
              <dd>
                {state.budget.steps_used}/{state.budget.steps_limit ?? "不限"} 步 ·{" "}
                {state.budget.tool_calls_used}/{state.budget.tool_calls_limit} 次工具 ·{" "}
                {state.budget.tokens_used.toLocaleString("zh-CN")} Token
                {state.budget.unknown_usage_calls
                  ? `（${state.budget.unknown_usage_calls} 次用量未上报）`
                  : ""}
              </dd>
            </div>
          )}
          {state.plan && (
            <div>
              <dt>计划版本</dt>
              <dd>
                v{state.plan.version} · {state.plan.completed}/{state.plan.total} 已完成
              </dd>
            </div>
          )}
          {state.verified.length > 0 && (
            <div>
              <dt>已核验结论</dt>
              <dd>{state.verified.map((claim) => claim.detail).join("；")}</dd>
            </div>
          )}
        </dl>
      </details>
    </article>
  );
}

function ExecutionTree({ nodes }: { nodes: RunExecutionNodeView[] }) {
  const children = new Map<string | null, RunExecutionNodeView[]>();
  for (const node of nodes) {
    const key = node.parentId ?? null;
    children.set(key, [...(children.get(key) ?? []), node]);
  }
  function render(parent: string | null, depth: number) {
    const items = children.get(parent) ?? [];
    if (!items.length) return null;
    return (
      <ul className="execution-tree" data-depth={depth}>
        {items.map((node) => (
          <li key={node.id} data-status={node.status} data-kind={node.kind}>
            <span className="execution-kind">{kindLabel(node.kind)}</span>
            <span className="execution-title">{node.title}</span>
            <small className="muted">{node.summary}</small>
            {render(node.id, depth + 1)}
          </li>
        ))}
      </ul>
    );
  }
  return (
    <section className="analysis-execution" aria-label="分析过程">
      <div className="execution-heading">
        <strong>分析过程</strong>
        <span>工作流 · SubAgent</span>
      </div>
      {render(null, 0)}
    </section>
  );
}

function kindLabel(kind: RunExecutionNodeView["kind"]): string {
  return {
    model: "模型",
    narration: "旁白",
    tool: "工具",
    workflow: "工作流",
    skill: "Skill",
    subagent: "SubAgent",
    group: "并行组",
  }[kind];
}
