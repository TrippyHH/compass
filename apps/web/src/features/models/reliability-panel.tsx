"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { Play, RefreshCw, Square } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type {
  ReliabilityCatalog,
  ReliabilityEvent,
  ReliabilityScenario,
  ShowcaseCall,
  ShowcaseReport,
} from "@/contracts/models";

const STATUS_LABEL: Record<string, string> = {
  completed: "已完成",
  failed: "失败",
  canceled: "已取消",
  incomplete: "未完成",
};

const STOP_LABEL: Record<string, string> = {
  completed: "完成",
  non_retryable: "不可重试",
  attempts_exhausted: "次数耗尽",
  deadline_exceeded: "期限用尽",
  canceled: "取消",
  overloaded: "过载",
  cleanup_unconfirmed: "清理未确认",
};

function usageText(usage: ShowcaseCall["usage"] | null | undefined): string {
  if (!usage) return "未知";
  const input = usage.input_tokens ?? "未知";
  const output = usage.output_tokens ?? "未知";
  const reasoning = usage.reasoning_tokens ?? "未知";
  return "输入 " + input + " · 输出 " + output + " · 推理 " + reasoning;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

export function ReliabilityPanel() {
  const api = useDocumentSession();
  const [catalog, setCatalog] = useState<ReliabilityCatalog | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [scenario, setScenario] = useState("recover_429");
  const [running, setRunning] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [calls, setCalls] = useState<ShowcaseCall[]>([]);
  const [report, setReport] = useState<ShowcaseReport | null>(null);
  const [phase, setPhase] = useState("");
  const handle = useRef<{ abort(): void } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setCatalog(await api.request<ReliabilityCatalog>("platform/models/reliability/scenarios"));
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setLoading(false);
    }
  }, [api]);
  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);
  useEffect(
    () => () => {
      handle.current?.abort();
    },
    [],
  );

  const current: ReliabilityScenario | undefined = catalog?.items.find(
    (item) => item.id === scenario,
  );

  async function run() {
    if (running) return;
    const callId = crypto.randomUUID();
    setRunning(true);
    setRunId(callId);
    setPreviews({});
    setCalls([]);
    setReport(null);
    setError("");
    setNotice("");
    setPhase("正在启动演示…");
    let pending: Extract<ReliabilityEvent, { type: "final" }> | undefined;
    try {
      const stream = api.modelRequest<ReliabilityEvent>(
        "platform/models/reliability/runs",
        { call_id: callId, scenario },
        callId,
        (event) => {
          if (event.type === "start") {
            setPhase("演示已开始。");
            return;
          }
          if (event.type === "progress") {
            if (event.kind === "preview") {
              setPreviews((currentPreviews) => ({
                ...currentPreviews,
                [event.label]: (currentPreviews[event.label] ?? "") + event.text,
              }));
            }
            if (event.kind === "call_started") setPhase(event.label + "：执行中…");
            if (event.kind === "call_finished" && event.call) {
              setCalls((currentCalls) => {
                const next = currentCalls.filter((item) => item.sequence !== event.call!.sequence);
                return [...next, event.call!].sort((left, right) => left.sequence - right.sequence);
              });
              setPhase(event.label + "：" + (STATUS_LABEL[event.call.status] ?? event.call.status));
            }
            return;
          }
          // Keep the final until the browser has read a complete, clean stream.
          pending = event;
        },
      );
      handle.current = stream;
      await stream.done;
      if (!pending) {
        setError("演示未返回最终报告，请重新运行。");
      } else {
        const next = pending.report;
        setReport(next);
        setPreviews({});
        setPhase(
          next.status === "canceled"
            ? "演示已停止。"
            : next.status === "completed"
              ? "演示已完成。"
              : "演示未能完成。",
        );
      }
    } catch (cause) {
      setError(errorMessage(cause));
      setPhase("演示已中断。");
    } finally {
      setRunning(false);
      setRunId(null);
      handle.current = null;
      void load();
    }
  }

  async function stop() {
    if (!runId) return;
    setNotice("正在停止演示…");
    try {
      await api.request("platform/models/reliability/runs/" + runId + "/cancel", "POST", {});
    } catch (cause) {
      setNotice("");
      setError(errorMessage(cause));
    }
  }

  const visibleCalls = report?.calls ?? calls;
  return (
    <section className="panel">
      <div className="section-heading">
        <div>
          <h2>可靠性模拟测试</h2>
          <p className="muted">
            使用隔离 Gate 与内置模拟供应商运行真实
            Runtime、输出校验和可靠执行器；不访问真实厂商，不写入正式调用表。
          </p>
        </div>
        <div className="actions">
          <button className="secondary" onClick={() => void load()} disabled={loading || running}>
            <RefreshCw size={15} /> 刷新目录
          </button>
        </div>
      </div>
      {loading && <p className="muted">正在加载演示场景…</p>}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {notice && <p className="notice">{notice}</p>}
      {catalog && (
        <>
          <div className="test-layout">
            <div className="test-panel">
              <label>
                <span>预设场景</span>
                <select
                  value={scenario}
                  disabled={running}
                  onChange={(event) => {
                    setScenario(event.target.value);
                    setReport(null);
                    setCalls([]);
                    setPreviews({});
                    setPhase("");
                    setError("");
                  }}
                >
                  {catalog.items.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.title}
                    </option>
                  ))}
                </select>
              </label>
              {current && (
                <div className="muted">
                  <p>{current.summary}</p>
                  <p>预期：{current.expectation}</p>
                </div>
              )}
              <div className="actions">
                <button onClick={() => void run()} disabled={running || loading}>
                  <Play size={15} /> 运行演示
                </button>
                <button className="secondary" onClick={() => void stop()} disabled={!running}>
                  <Square size={14} /> 停止
                </button>
              </div>
              <p className="muted">
                每场最多 {catalog.max_calls} 条调用 / {catalog.max_seconds}{" "}
                秒；本进程同时只运行一场。
              </p>
            </div>
            <div className="test-panel">
              <h3>实时预览</h3>
              <p className="muted">{phase || "尚未运行。"}</p>
              <div className="result-text">
                {visibleCalls.length
                  ? visibleCalls.map((call) => (
                      <p key={call.sequence}>
                        <strong>{call.label}：</strong>
                        {call.preview || previews[call.label] || "（无正文）"}
                      </p>
                    ))
                  : Object.entries(previews).map(([label, text]) => (
                      <p key={label}>
                        <strong>{label}：</strong>
                        {text}
                      </p>
                    ))}
              </div>
            </div>
          </div>
          {visibleCalls.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>调用</th>
                    <th>状态 / 停止原因</th>
                    <th>尝试</th>
                    <th>用量</th>
                    <th>可提交</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleCalls.map((call) => (
                    <tr key={call.sequence}>
                      <td>
                        <strong>{call.label}</strong>
                        <div className="muted mono">#{call.sequence}</div>
                      </td>
                      <td>
                        <span className="status">{STATUS_LABEL[call.status] ?? call.status}</span>
                        <div className="muted">
                          {STOP_LABEL[call.stop_reason] ?? call.stop_reason}
                        </div>
                      </td>
                      <td>
                        {call.attempts.length} 次
                        <div className="muted">
                          {call.attempts
                            .map((attempt) =>
                              [
                                attempt.number +
                                  "·" +
                                  (STATUS_LABEL[attempt.status] ?? attempt.status),
                                attempt.error_code ?? "无错误",
                                attempt.cleanup_confirmed ? "已清理" : "隔离",
                              ].join(" "),
                            )
                            .join("；")}
                        </div>
                      </td>
                      <td>{usageText(call.usage)}</td>
                      <td>{call.submitted ? "是" : "否"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {report && (
            <div className="notice">
              <p>
                <strong>模拟结果：</strong>
                {STATUS_LABEL[report.status] ?? report.status} · 用时 {report.duration_ms} ms
              </p>
              <p>
                容量：峰值执行 {report.capacity.peak_active}/{report.capacity.capacity} · 峰值逻辑
                {report.capacity.peak_inflight}/{report.capacity.max_inflight} · 隔离
                {report.capacity.quarantined} · 剩余 {report.capacity.remaining}
              </p>
              <p>可提交结果 {report.submitted_answers.length} 份；本场结束丢弃隔离容量。</p>
              {report.note && <p className="muted">{report.note}</p>}
            </div>
          )}
          <p className="muted">
            演示结果标记 simulation；场景枚举与 call_id
            由服务端校验，不接受供应商地址、凭据、脚本或可提高资源上限的参数。
          </p>
        </>
      )}
    </section>
  );
}
