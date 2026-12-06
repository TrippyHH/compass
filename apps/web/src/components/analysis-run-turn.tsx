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
  runErrorText,
  runStatusLabel,
  type RunToolView,
  type RunTurnState,
} from "@/client/analysis-run";
import { CopyValue } from "./ui/copy-value";

// 工具卡状态文案；卡片只按 tool_call_id 更新，不重新排序。
const TOOL_STATUS: Record<RunToolView["status"], string> = {
  running: "查询中",
  ok: "已完成",
  empty: "无数据",
  error: "查询失败",
};

function ToolIcon({ status }: { status: RunToolView["status"] }) {
  if (status === "running") return <Loader2 size={14} className="spin" aria-hidden />;
  if (status === "ok") return <Check size={14} aria-hidden />;
  if (status === "error") return <AlertTriangle size={14} aria-hidden />;
  return <CircleDashed size={14} aria-hidden />;
}

export function AnalysisRunTurn({
  state,
  alias,
  traceId,
  onDownload,
}: {
  state: RunTurnState;
  alias: string;
  traceId?: string | null;
  onDownload: (file: Extract<AnalysisFile, { status: "ready" }>) => void;
}) {
  // 过程区默认展开；收到首个完整成功终态时自动折叠一次，之后由用户控制。
  const [open, setOpen] = useState(true);
  const toggle = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const collapsed = useRef(false);
  const error = state.errorText || runErrorText(state.result);
  const readyFile = state.file?.status === "ready" ? state.file : null;

  // 自动折叠只发生一次；若焦点正在被隐藏的内容里，先把焦点移回切换按钮。
  useEffect(() => {
    if (state.phase !== "completed" || !state.finalAnswer || collapsed.current) return;
    collapsed.current = true;
    if (content.current?.contains(document.activeElement)) toggle.current?.focus();
    setOpen(false);
  }, [state.phase, state.finalAnswer]);

  const running = ["starting", "running", "stopping"].includes(state.phase);

  return (
    <article className="chat-message assistant analysis-run" aria-busy={running}>
      <header>
        <span className="model-badge">{alias}</span>
        <span className="muted">{runStatusLabel(state.phase)}</span>
        <span className="visually-hidden" role="status">
          {runStatusLabel(state.phase)}
        </span>
      </header>

      {running && (
        <p className="chat-classification muted analysis-narration">
          {state.phase === "stopping"
            ? "正在停止后续派发并清理执行资源…"
            : state.steps
              ? `分析进行中，已推进 ${state.steps} 步。`
              : "正在创建分析任务…"}
        </p>
      )}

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
              {state.tools.length} 次查询 · {runStatusLabel(state.phase)}
            </small>
          </button>
          {open && (
            <div ref={content} className="analysis-process-body">
              <ol className="tool-list">
                {state.tools.map((tool) => (
                  <li key={tool.id} className="tool-card" data-status={tool.status}>
                    <span className="tool-status">
                      <ToolIcon status={tool.status} />
                      {TOOL_STATUS[tool.status]}
                    </span>
                    <span className="tool-name">{tool.name}</span>
                    <span className="tool-summary">{tool.summary}</span>
                    {tool.errorCode && <small className="tool-error">{tool.errorCode}</small>}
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
          <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml>
            {state.finalAnswer}
          </ReactMarkdown>
        </div>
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
        </p>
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
        </dl>
      </details>
    </article>
  );
}
