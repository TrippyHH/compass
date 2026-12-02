"use client";
import { useCallback, useEffect, useState } from "react";
import { ExternalLink, RefreshCw } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type {
  ModelComparison,
  ModelComparisonRow,
  ObservabilityPanelStatus,
  ProviderPage,
} from "@/contracts/models";
import * as dto from "@/contracts/models";

const MODE_LABEL: Record<string, string> = {
  disabled: "未启用",
  unconfigured: "未配置",
  metadata: "已启用 · 仅安全元信息",
  content: "已启用 · 含受限正文",
};

const LAST_EXPORT_LABEL: Record<string, string> = {
  never: "尚无导出结果",
  success: "最近一批导出成功",
  failure: "最近一批导出失败",
};

const WINDOW_LABEL: Record<dto.ModelComparisonWindow, string> = {
  "1h": "最近 1 小时",
  "24h": "最近 24 小时",
  "7d": "最近 7 天",
};

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

function countText(value: number | null | undefined): string {
  return value === null || value === undefined ? "未提供" : String(value);
}

function rateText(value: number | null | undefined): string {
  return value === null || value === undefined ? "未提供" : `${(value * 100).toFixed(1)}%`;
}

function durationText(value: number | null | undefined): string {
  return value === null || value === undefined ? "未提供" : `${Math.round(value)} ms`;
}

function tokenText(row: ModelComparisonRow): string {
  const input =
    row.known_input_tokens === null || row.known_input_tokens === undefined
      ? "输入 未提供"
      : `输入 ${row.known_input_tokens}`;
  const output =
    row.known_output_tokens === null || row.known_output_tokens === undefined
      ? "输出 未提供"
      : `输出 ${row.known_output_tokens}`;
  const base = `${input} · ${output}`;
  return (row.unknown_usage_attempts ?? 0) > 0
    ? `${base} · 已知部分（未知 ${row.unknown_usage_attempts} 次）`
    : base;
}

function costText(row: ModelComparisonRow): string {
  const unknown = row.unknown_cost_attempts ?? 0;
  if (row.known_estimated_usd === null || row.known_estimated_usd === undefined) {
    return unknown > 0 ? `未提供（未知 ${unknown} 次）` : "未提供";
  }
  const base = `${row.known_estimated_usd.toFixed(6)} 估算费用（USD）`;
  return unknown > 0 ? `${base} · 已知部分（未知 ${unknown} 次）` : base;
}

export function ObservabilityPanel() {
  const api = useDocumentSession();
  const [status, setStatus] = useState<ObservabilityPanelStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [statusError, setStatusError] = useState("");
  const [providers, setProviders] = useState<ProviderPage["items"]>([]);
  const [providersError, setProvidersError] = useState("");
  const [providerA, setProviderA] = useState("");
  const [providerB, setProviderB] = useState("");
  const [timeWindow, setTimeWindow] = useState<dto.ModelComparisonWindow>("24h");
  const [comparison, setComparison] = useState<ModelComparison | null>(null);
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonError, setComparisonError] = useState("");
  const [comparisonStale, setComparisonStale] = useState(false);

  const loadStatus = useCallback(async () => {
    setStatusLoading(true);
    setStatusError("");
    try {
      setStatus(await api.request<ObservabilityPanelStatus>("platform/models/observability"));
    } catch {
      setStatusError("暂时无法读取观测状态，请重新加载。");
    } finally {
      setStatusLoading(false);
    }
  }, [api]);

  const loadProviders = useCallback(async () => {
    setProvidersError("");
    try {
      const page = await api.request<ProviderPage>("platform/models?page=1&page_size=100");
      // Only generation providers participate in the main-inference comparison.
      const candidates = page.items.filter((provider) => provider.kind === "llm");
      setProviders(candidates);
      setProviderA((current) => current || (candidates[0]?.id ?? ""));
      setProviderB((current) => current || (candidates[1]?.id ?? ""));
    } catch (cause) {
      setProvidersError(errorMessage(cause));
    }
  }, [api]);

  useEffect(() => {
    // The section reads status on entry only; it never polls the Agent.
    const timer = window.setTimeout(() => {
      void loadStatus();
      void loadProviders();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [loadProviders, loadStatus]);

  async function queryComparison() {
    if (!providerA || !providerB || providerA === providerB) {
      setComparisonError("请选择两个不同的模型。");
      return;
    }
    setComparisonLoading(true);
    setComparisonError("");
    setComparisonStale(false);
    const params = new URLSearchParams({
      provider_a: providerA,
      provider_b: providerB,
      window: timeWindow,
    });
    try {
      const value = await api.request<ModelComparison>(
        `platform/models/observability/summary?${params.toString()}`,
      );
      setComparison(value);
    } catch {
      // Keep the previous table visible but clearly mark it as not current.
      setComparisonError("暂时无法读取模型对比，请重试。");
      setComparisonStale(Boolean(comparison));
    } finally {
      setComparisonLoading(false);
    }
  }

  const canQuery = Boolean(providerA && providerB && providerA !== providerB);
  const noSamples =
    comparison !== null &&
    comparison.rows.every(
      (row) =>
        row.data_state !== "unavailable" &&
        (row.logical_count ?? 0) === 0 &&
        (row.attempt_count ?? 0) === 0,
    );
  return (
    <section className="panel">
      <div className="section-heading">
        <div>
          <h2>调用观测</h2>
          <p className="muted">
            仅平台管理员可用。Trace 树与趋势图在 Langfuse
            查看；这里只提供本实例自诊断和一个固定只读对比表。
          </p>
        </div>
        <div className="actions">
          <button className="secondary" onClick={() => void loadStatus()} disabled={statusLoading}>
            <RefreshCw size={15} /> 刷新状态
          </button>
        </div>
      </div>
      {statusLoading && <p className="muted">正在读取观测状态…</p>}
      {statusError && (
        <p role="alert" className="error">
          {statusError}{" "}
          <button className="secondary compact" onClick={() => void loadStatus()}>
            重新加载
          </button>
        </p>
      )}
      {status && (
        <>
          <dl className="chat-routing">
            <div>
              <dt>Langfuse</dt>
              <dd>
                {status.langfuse_url ? (
                  <a
                    className="secondary compact"
                    href={status.langfuse_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <ExternalLink size={14} /> 打开 Langfuse
                  </a>
                ) : (
                  <>
                    <button className="secondary compact" disabled>
                      <ExternalLink size={14} /> 打开 Langfuse
                    </button>
                    <span className="muted"> 尚未配置 Langfuse 入口，请联系平台管理员。</span>
                  </>
                )}
              </dd>
            </div>
            <div>
              <dt>导出</dt>
              <dd>
                {status.mode === "disabled" ? "调用观测未启用。" : MODE_LABEL[status.mode]}{" "}
                <span className="muted">
                  · {LAST_EXPORT_LABEL[status.last_export]} · 实例 {status.instance_id} · 采样{" "}
                  {status.sample_ratio}
                </span>
              </dd>
            </div>
            <div>
              <dt>当前进程</dt>
              <dd>
                待导出 {status.queue_depth} / {status.queue_capacity} · 丢弃 {status.dropped_spans}{" "}
                · 导出失败 {status.export_errors}
              </dd>
            </div>
          </dl>
          {status.last_export === "failure" && (
            <p className="notice">观测导出异常，模型调用继续运行；部分观测数据可能缺失。</p>
          )}
        </>
      )}

      <h3>模型对比</h3>
      <p className="muted">
        固定只读对比：两个已配置模型、本机环境、三个时间窗口。逻辑调用与实际尝试分开统计，未知用量不以零代替。
      </p>
      {providersError && (
        <p role="alert" className="error">
          模型清单加载失败，请重试。{" "}
          <button className="secondary compact" onClick={() => void loadProviders()}>
            重新加载
          </button>
        </p>
      )}
      <div className="actions">
        <label>
          模型 A
          <select
            aria-label="模型 A"
            value={providerA}
            onChange={(event) => setProviderA(event.target.value)}
            disabled={comparisonLoading}
          >
            {providers.map((provider) => (
              <option key={provider.id} value={provider.id}>
                {provider.alias} · {provider.api_model}
              </option>
            ))}
          </select>
        </label>
        <label>
          模型 B
          <select
            aria-label="模型 B"
            value={providerB}
            onChange={(event) => setProviderB(event.target.value)}
            disabled={comparisonLoading}
          >
            {providers.map((provider) => (
              <option key={provider.id} value={provider.id}>
                {provider.alias} · {provider.api_model}
              </option>
            ))}
          </select>
        </label>
        <label>
          时间窗口
          <select
            aria-label="时间窗口"
            value={timeWindow}
            onChange={(event) => setTimeWindow(event.target.value as dto.ModelComparisonWindow)}
            disabled={comparisonLoading}
          >
            {dto.modelComparisonWindows.map((value) => (
              <option key={value} value={value}>
                {WINDOW_LABEL[value]}
              </option>
            ))}
          </select>
        </label>
        <button onClick={() => void queryComparison()} disabled={comparisonLoading || !canQuery}>
          查询
        </button>
      </div>
      {providers.length < 2 && (
        <p className="muted">至少配置两个模型后才能比较；当前只有 {providers.length} 个。</p>
      )}
      {comparisonLoading && <p className="muted">正在读取模型对比…</p>}
      {comparisonError && (
        <p role="alert" className="error">
          {comparisonError}{" "}
          <button className="secondary compact" onClick={() => void queryComparison()}>
            重试
          </button>
          {comparisonStale && <span className="muted"> 以下为上次查询结果，非最新。</span>}
        </p>
      )}
      {comparison && (
        <>
          {noSamples ? (
            <p className="muted">所选范围暂无调用数据。</p>
          ) : (
            <div className="table-wrap">
              <table>
                <caption className="muted">
                  {WINDOW_LABEL[comparison.window]} · {comparison.environment} ·{" "}
                  {new Date(comparison.from_timestamp).toLocaleString()} 至{" "}
                  {new Date(comparison.to_timestamp).toLocaleString()} · 采样{" "}
                  {comparison.sample_ratio} · 观测数据可能缺失
                </caption>
                <thead>
                  <tr>
                    <th>模型</th>
                    <th>逻辑调用</th>
                    <th>实际尝试</th>
                    <th>成功率</th>
                    <th>耗时</th>
                    <th>Token</th>
                    <th>估算费用（USD）</th>
                  </tr>
                </thead>
                <tbody>
                  {comparison.rows.map((row) => (
                    <tr key={row.provider_id}>
                      <td>
                        <span className="mono">{row.model}</span>
                        <div className="muted mono">{row.provider_id}</div>
                        {row.data_state === "unavailable" && (
                          <div className="muted">数据不可用，请稍后重试。</div>
                        )}
                        {row.data_state === "partial" && (
                          <div className="muted">部分样本未知，展示“已知部分”。</div>
                        )}
                      </td>
                      <td>{countText(row.logical_count)}</td>
                      <td>{countText(row.attempt_count)}</td>
                      <td>{rateText(row.success_rate)}</td>
                      <td>{durationText(row.mean_duration_ms)}</td>
                      <td>{tokenText(row)}</td>
                      <td>{costText(row)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="muted">
            通过观测编号或调用编号在 Langfuse 检索；逻辑调用量与 Attempt
            数在本表分开统计，分类阶段不计入主模型调用量。
          </p>
        </>
      )}
    </section>
  );
}
