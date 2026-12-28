"use client";

import { useMemo, useState } from "react";
import { Activity, Layers3, ShieldCheck, Timer, RefreshCw, Terminal } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type { PagePayload } from "@/contracts/page";
import {
  client,
  Empty,
  label,
  percent,
  SourceBar,
  total,
  useData,
  type S,
  type Api,
  type Filters,
} from "./client";
import { Mcp, Samples, Security } from "./actions";
import { Trace } from "./trace";
import "./contextops.css";

const tabs = ["全链路轨迹", "意图识别观测", "异常与耗时观测", "安全与审计", "Badcase 与局部回放"];
const counts = (v: Record<string, number>) =>
  Object.entries(v)
    .map(([k, n]) => label(k) + " " + n)
    .join(" · ") || "—";

function Overview({ data }: { data: S["ContextOverview"] }) {
  const has = data.run_count > 0;
  return (
    <>
      <div className="cx-kpis">
        {[
          {
            title: "上下文淘汰率",
            icon: Layers3,
            value: percent(data.drop_rate),
            hint:
              "成功率　压缩 " +
              percent(data.compressed_success) +
              " / 未压缩 " +
              percent(data.uncompressed_success),
          },
          {
            title: "运行耗时 P95",
            icon: Timer,
            value: data.duration ? data.duration.p95_ms + " ms" : "—",
            hint: "上下文准备占比 " + percent(data.preparation_ratio),
          },
          {
            title: "运行异常",
            icon: Activity,
            value: has ? total(data.failures) : "—",
            hint: counts(data.failures),
          },
          {
            title: "安全与合规",
            icon: ShieldCheck,
            value: has ? total(data.security) : "—",
            hint: counts(data.security),
          },
        ].map((c) => (
          <article key={c.title}>
            <span>
              <c.icon size={16} />
              {c.title}
            </span>
            <strong>{c.value}</strong>
            <small>{c.hint}</small>
          </article>
        ))}
      </div>
      <div className="cx-metrics">
        <span>
          会话 <b>{has ? data.session_count : "—"}</b>
        </span>
        <span>
          Run <b>{has ? data.run_count : "—"}</b>
        </span>
        <span>
          平均轮数 <b>{data.avg_turns ?? "—"}</b>　范围 {data.min_turns ?? "—"} –{" "}
          {data.max_turns ?? "—"}
        </span>
        <span>
          平均搜索轮数 <b>{data.avg_search_turns ?? "—"}</b>
        </span>
        <span>
          Tool Search · {data.tool_search_run_count ?? 0} 次运行 ·{" "}
          {data.tool_search_call_count ?? 0} 次检索
        </span>
        <span>
          命中率 <b>{percent(data.tool_search_hit_rate ?? null)}</b>
        </span>
        <span>
          平均声明节省 <b>{percent(data.tool_search_saving_rate ?? null)}</b>
        </span>
        <span>轮次 {counts(data.turn_completion_breakdown)}</span>
        <span>结果 {counts(data.terminal_outcome_counts)}</span>
      </div>
      {has && (
        <details>
          <summary>各来源 Token 占比 · UTF-8 预算上界</summary>
          <SourceBar values={data.source_tokens} />
        </details>
      )}
    </>
  );
}

function Insights({
  api,
  filters,
  intents,
  drill,
  hotspot,
}: {
  api: Api;
  filters: Filters;
  intents: boolean;
  drill: (v: string) => void;
  hotspot: (v: string) => void;
}) {
  const { data, error } = useData<S["ContextIntents"] | S["ContextAnomalies"]>(
    api,
    intents ? "intents" : "anomalies",
    filters,
  );
  if (!data) return <Empty error={error} loading />;
  const times = "distribution" in data ? data.distribution : data.stages;
  const max = Math.max(1, ...Object.values(times).map((v) => v.p95_ms));
  const numbers =
    "failures" in data
      ? data.failures
      : Object.fromEntries(Object.entries(times).map(([k, v]) => [k, v.count]));
  return (
    <>
      <div className="cx-split">
        <section className="cx-panel">
          <h3>{intents ? "意图分类占比" : "高频失败环节"}</h3>
          {!Object.keys(numbers).length && <Empty />}
          {Object.entries(numbers).map(([k, n]) => (
            <button className="cx-bar" disabled={intents} onClick={() => hotspot(k)} key={k}>
              <span>{label(k)}</span>
              <i>
                <b style={{ width: percent(n / total(numbers)) }} />
              </i>
              <span>{intents ? percent(n / total(numbers)) : n + " 次 ↗"}</span>
            </button>
          ))}
          {"classifiers" in data && (
            <div className="cx-legend">
              {Object.entries(data.classifiers).map(([k, n]) => (
                <span key={k}>
                  {label(k)} {percent(n / total(data.classifiers))}
                </span>
              ))}
            </div>
          )}
        </section>
        <section className="cx-panel">
          <h3>耗时分布 · P50 → P95</h3>
          {Object.entries(times).map(([k, v]) => (
            <div key={k} className="cx-bar">
              <span>{label(k)}</span>
              <i>
                <b
                  className="cx-range"
                  style={{
                    marginLeft: percent(v.p50_ms / max),
                    width: percent((v.p95_ms - v.p50_ms) / max),
                  }}
                />
              </i>
              <span>
                {v.p50_ms} – {v.p95_ms} ms
              </span>
            </div>
          ))}
          {!Object.keys(times).length && <Empty />}
        </section>
      </div>
      <section className="cx-panel">
        <h3>{intents ? "近期意图判决" : "异常 Run 明细"}</h3>
        {data.recent.map((r) => (
          <button key={r.run_id} className="cx-line" onClick={() => drill(r.run_id)}>
            <strong>{r.run_id.slice(0, 8)}</strong>
            <span>{label(r.scene_id)}</span>
            <span>
              {label(r.status)} · {r.duration_ms} ms
            </span>
            <span>{r.failures.map(label).join(" / ")}</span>查看轨迹 ↗
          </button>
        ))}
        {!data.recent.length && <Empty />}
      </section>
    </>
  );
}

export function ContextOpsPage({
  payload,
  tenantId,
  workspaceId,
}: {
  payload: PagePayload;
  tenantId: string;
  workspaceId: string;
}) {
  const session = useDocumentSession();
  const api = useMemo(
    () => client(session, tenantId, workspaceId),
    [session, tenantId, workspaceId],
  );
  const admin = payload.session.isPlatformAdmin;
  const [tab, pick] = useState(0),
    [mcp, open] = useState(false),
    [refresh, update] = useState(0);
  const [filters, set] = useState<Filters>({ window: "24h" });
  const [initial, run] = useState(
    () => new URL(payload.viewKey, "https://compass.local").searchParams.get("run") ?? "",
  );
  const [failure, stage] = useState("");
  const { data, error } = useData<S["ContextOverview"]>(api, "overview", filters, refresh);
  const options = useData<S["ContextOverview"]>(
    api,
    "overview",
    filters.window ? { window: filters.window } : {},
    refresh,
  );
  function select(key: string, title: string, values: string[]) {
    return (
      <select
        aria-label={title}
        value={filters[key] ?? ""}
        onChange={(e) => {
          set({ ...filters, [key]: e.target.value });
          run("");
          stage("");
        }}
      >
        {key !== "window" && <option value="">{title}</option>}
        {Array.from(new Set([...values, ...(filters[key] ? [filters[key]] : [])])).map((v) => (
          <option key={v} value={v}>
            {key === "policy_digest"
              ? "Policy " + v.slice(0, 8)
              : key === "actor_id"
                ? "成员 " + v.slice(0, 8)
                : v}
          </option>
        ))}
      </select>
    );
  }
  return (
    <div className="cx cx-page">
      <div className="cx-row">
        <h2>{admin ? "ContextOps 控制台" : "我的运行轨迹"}</h2>
        <div className="cx-row">
          {select("window", "时间窗", ["24h", "7d", "30d"])}
          {admin && select("actor_id", "全部成员", options.data?.actors ?? [])}
          {select("scene_id", "全部场景", options.data?.scenes ?? [])}
          {select("policy_digest", "全部 Policy", options.data?.policies ?? [])}
          <button onClick={() => update((v) => v + 1)} aria-label="刷新观测数据">
            <RefreshCw size={14} />
          </button>
          {admin && (
            <button onClick={() => open(true)}>
              <Terminal size={14} /> 只读 MCP
            </button>
          )}
        </div>
      </div>
      {data ? <Overview data={data} /> : <Empty loading error={error} />}
      <nav aria-label="观测视图">
        {tabs.slice(0, admin ? 5 : 3).map((v, i) => (
          <button key={v} aria-pressed={tab === i} onClick={() => pick(i)}>
            {v}
          </button>
        ))}
      </nav>
      <div key={JSON.stringify(filters) + refresh}>
        {tab === 0 ? (
          <>
            {failure && <button onClick={() => stage("")}>失败环节 · {label(failure)} ×</button>}
            <Trace
              key={failure}
              api={api}
              filters={{ ...filters, failed_stage: failure }}
              initial={initial}
              admin={admin}
              saved={() => pick(4)}
            />
          </>
        ) : tab < 3 ? (
          <Insights
            api={api}
            filters={filters}
            intents={tab === 1}
            drill={(v) => {
              stage("");
              run(v);
              pick(0);
            }}
            hotspot={(v) => {
              stage(v);
              run("");
              pick(0);
            }}
          />
        ) : admin && tab === 3 ? (
          <Security api={api} filters={filters} />
        ) : (
          admin && <Samples api={api} filters={filters} />
        )}
      </div>
      {mcp && admin && <Mcp api={api} close={() => open(false)} />}
    </div>
  );
}
