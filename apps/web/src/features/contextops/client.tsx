import { useEffect, useState } from "react";
import type { components } from "@/generated/api";
import type { DocumentSession } from "@/client/request-scope";

export type S = components["schemas"];
export type Run = S["ContextRun"];
export type Node = S["ContextNode"];
export type Filters = Record<string, string>;
export const stages: Filters = {
  intent: "意图识别",
  research: "研究与搜索",
  compile: "安全与编译",
  generate: "推理与回答",
};
export const labels: Filters = {
  ...stages,
  completed: "已完成",
  compiled: "已装配",
  failed: "失败",
  empty: "空结果",
  waiting: "等待确认",
  running: "运行中",
  canceled: "已取消",
  security: "安全拦截",
  budget: "预算截断",
  retrieval_empty: "检索空结果",
  run_failed: "运行失败",
  text: "文本结论",
  artifact: "含产物",
  tool: "工具",
  instruction: "系统指令",
  metric: "指标口径",
  conversation: "会话",
  organization: "组织",
  summary: "摘要",
  model: "模型调用",
  database_query: "数据库查询",
  intent_jev: "JEV",
  intent_flash: "Flash",
  fallback: "兜底",
  unknown: "暂无摘要",
  pii_redacted: "敏感信息脱敏",
  injection_blocked: "注入拦截",
  injection_stripped: "可疑句剥离",
  tenant_mismatch_rejected: "跨域拒绝",
  trust_downgraded: "降低信任",
  snapshot_viewed: "快照读取",
  snapshot_denied: "快照拒绝",
  mcp_queried: "MCP 查询",
};
export const label = (key: string) => labels[key] ?? key;
export const percent = (n: number | null) => (n == null ? "—" : (n * 100).toFixed(1) + "%");
export const total = (values: Record<string, number>) =>
  Object.values(values).reduce((a, b) => a + b, 0);
export const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "读取失败，请稍后重试。";
export function client(session: DocumentSession, tenantId: string, workspaceId: string) {
  return <T,>(path: string, filters: Filters = {}, body?: unknown, signal?: AbortSignal) => {
    const query = new URLSearchParams({ tenantId, workspaceId });
    for (const [k, v] of Object.entries(filters)) if (v) query.set(k, v);
    return session.request<T>("contextops/" + path + "?" + query, body ? "POST" : "GET", body, {
      signal,
      retainOnNotFound: true,
    });
  };
}
export type Api = ReturnType<typeof client>;

export function useData<T>(
  api: Api,
  path: string,
  filters: Filters = {},
  revision = 0,
): { data?: T; error?: string } {
  const key = JSON.stringify(filters);
  const id = path + key + revision;
  const [result, set] = useState<{ id: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!path) return;
    // 取消旧筛选并用请求标识隔离响应，避免切换时间窗后出现上一组数据。
    const ctl = new AbortController();
    api<T>(path, JSON.parse(key), undefined, ctl.signal)
      .then((data) => {
        if (!ctl.signal.aborted) set({ id, data });
      })
      .catch((e) => {
        if (!ctl.signal.aborted) set({ id, error: errorText(e) });
      });
    return () => ctl.abort();
  }, [api, id, path, key]);
  return result?.id === id ? result : {};
}
export function Empty({ error, loading }: { error?: string; loading?: boolean }) {
  return (
    <div className={loading ? "cx-skeleton" : "cx-empty"} role={error ? "alert" : "status"}>
      {error ?? (loading ? "正在读取观测数据…" : "当前筛选条件下暂无观测记录")}
    </div>
  );
}
export function Segments({
  items,
  value,
  onChange,
}: {
  items: string[];
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <div className="cx-seg">
      {items.map((k) => (
        <button key={k} aria-pressed={value === k} onClick={() => onChange(k)}>
          {k}
        </button>
      ))}
    </div>
  );
}
export function SourceBar({ values }: { values: Record<string, number> }) {
  const entries = Object.entries(values).filter(([, n]) => n > 0),
    sum = total(values);
  const colors = ["#266659", "#8cb6a1", "#d6a456", "#778eaf", "#ac89ad", "#98a8a2"];
  return sum ? (
    <>
      <div className="cx-stack">
        {entries.map(([k, n], i) => (
          <i key={k} style={{ width: percent(n / sum), background: colors[i % colors.length] }} />
        ))}
      </div>
      <div className="cx-legend">
        {entries.map(([k, n], i) => (
          <span key={k}>
            <i style={{ background: colors[i % colors.length] }} />
            {label(k)} {percent(n / sum)} · {n}
          </span>
        ))}
      </div>
    </>
  ) : (
    <span>—</span>
  );
}
export function Funnel({ data }: { data: Record<string, number> }) {
  return (
    <div className="cx-funnel">
      {["candidate", "filtered", "ranked", "compacted", "window"].map((k, i) => (
        <div key={k} style={{ background: "rgba(38,102,89," + (0.055 + i * 0.045) + ")" }}>
          <span>{["候选", "过滤", "排序", "压缩", "进窗"][i]}</span>
          <b>{data[k] ?? "—"}</b>
        </div>
      ))}
    </div>
  );
}
