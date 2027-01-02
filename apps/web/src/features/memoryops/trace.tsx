"use client";
import { useState } from "react";
import type { Trace } from "@/contracts/memory-ops";
import { type Client, time, pct, useRead, Pending, Dialog } from "./shared";
const names: Record<string, string> = {
  preload: "预加载",
  search: "混合检索",
  apply: "推理应用",
  extract: "抽取门控",
  store: "落库索引",
  evolve: "整合与遗忘",
};
const outcomes: Record<string, string> = {
  ok: "正常",
  skipped: "跳过",
  rejected: "拦截",
  degraded: "降级",
  error: "错误",
};
const reasons: Record<string, string> = {
  no_hits: "未命中",
  missed_alias: "别名漏召",
  memory_unavailable: "记忆服务不可用",
  embedding_timeout: "向量超时",
  embedding_unavailable: "向量不可用",
  simple_qa: "简单问答",
  not_eligible: "未触发提炼",
  rule_fallback: "规则降级",
  adherence_ignored: "未落实偏好",
  contradiction: "疑似冲突",
  poison_blocked: "阻断投毒",
  revoked_by_user: "主动遗忘保护",
};
type Entry = Trace["events"][number];
export function TracePage({ c }: { c: Client }) {
  const [run, lookup] = useState(() =>
    typeof window === "undefined" ? "" : (new URLSearchParams(location.search).get("run") ?? ""),
  );
  const [single, mode] = useState(!!run),
    [node, select] = useState("preload"),
    [entry, inspect] = useState<Entry>();
  const all = useRead<Trace>(c, "trace/summary", single ? 0 : 15000);
  const one = useRead<Trace>(c, single && run ? "trace/runs/" + encodeURIComponent(run) : "");
  const { value: data, message } = single && run ? one : all;
  const events = data?.events.filter((e) => node === e.stage) ?? [],
    m = data?.nodes[node];
  const runs = [
    ...new Set((all.value?.events.map((e) => e.run_id).filter(Boolean) ?? []) as string[]),
  ];
  return (
    <section className="mo-panel">
      <header>
        <h2>双回路观测</h2>
        <div className="mo-row">
          <button aria-pressed={!single} onClick={() => mode(false)}>
            全局实时（近 1 小时）
          </button>
          <button aria-pressed={single} onClick={() => mode(true)}>
            单任务回放
          </button>
        </div>
      </header>
      {single && (
        <form
          className="mo-row"
          onSubmit={(e) => {
            e.preventDefault();
            lookup(String(new FormData(e.currentTarget).get("run")).trim());
            c.refresh();
          }}
        >
          <input
            name="run"
            key={run}
            defaultValue={run}
            required
            aria-label="任务编号"
            placeholder="选择或输入任务编号"
            list="mo-runs"
          />
          <datalist id="mo-runs">
            {runs.map((id) => (
              <option key={id} value={id} />
            ))}
          </datalist>
          <button className="mo-primary">回放任务</button>
        </form>
      )}
      {single && !run ? (
        <p>最近 {runs.length} 个任务可供选择，也可以输入任务编号。</p>
      ) : !data ? (
        <Pending message={message} retry={c.refresh} />
      ) : (
        <>
          <div className="mo-flow">
            <svg viewBox="0 0 900 210" preserveAspectRatio="none" aria-hidden>
              <path
                d="M150 50H750Q888 50 888 105T750 160H150Q12 160 12 105T150 50"
                fill="none"
                stroke="#86af9d"
                strokeWidth="2"
                strokeDasharray="7 5"
              />
            </svg>
            {Object.keys(names).map((k, i) => {
              const stat = data.nodes[k];
              const skipped = single && (!stat || stat.skipped_rate === 100);
              return (
                <button
                  key={k}
                  aria-pressed={node === k}
                  data-skip={skipped}
                  onClick={() => select(k)}
                >
                  <small>
                    {i < 3 ? "在线供给" : "异步维护"} · 0{i + 1}
                  </small>
                  <b>
                    {names[k]} {i < 3 ? "→" : "←"}
                  </b>
                  <span>
                    {skipped
                      ? "已跳过"
                      : !stat
                        ? "暂无事件"
                        : (single ? stat.total + " 次" : stat.per_minute + " 次/分") +
                          " · 降级 " +
                          pct(stat.degraded_rate)}
                  </span>
                </button>
              );
            })}
          </div>
          <h3>
            {names[node]} · {single ? "任务记录" : "最近一小时"}
          </h3>
          {m && (
            <>
              <div className="mo-four">
                <span>
                  事件 <b>{m.total}</b>
                </span>
                <span>
                  95 分位耗时 <b>{m.p95 == null ? "暂无样本" : m.p95 + " 毫秒"}</b>
                </span>
                <span>
                  跳过 <b>{pct(m.skipped_rate)}</b>
                </span>
                <span>
                  降级 <b>{pct(m.degraded_rate)}</b>
                </span>
              </div>
              <small>
                {node === "search"
                  ? "精确 " +
                    (m.exact ?? 0) +
                    " · 词法 " +
                    (m.lexical ?? 0) +
                    " · 标签 " +
                    (m.tag ?? 0) +
                    " · 向量 " +
                    (m.vector ?? 0)
                  : node === "preload"
                    ? "占用词元 " + (m.tokens ?? 0)
                    : node === "evolve"
                      ? "压缩率 " + pct(m.compression) + " · 零残留率 " + pct(m.zero_residue)
                      : "拦截率 " + pct(m.rejected_rate) + " · 冲突 " + m.contradictions}
              </small>
            </>
          )}
          {!events.length ? (
            <p>{single ? "此任务未触发该节点。" : "当前窗口没有事件。"}</p>
          ) : (
            <div className="mo-scroll">
              <table>
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>任务</th>
                    <th>结果</th>
                    <th>耗时</th>
                    <th>查看</th>
                  </tr>
                </thead>
                <tbody>
                  {events.map((e) => (
                    <tr key={e.id}>
                      <td>{time(e.created_at)}</td>
                      <td>
                        {e.run_id ? (
                          <button
                            className="mo-link"
                            onClick={() => {
                              mode(true);
                              lookup(e.run_id!);
                            }}
                          >
                            {e.run_id}
                          </button>
                        ) : (
                          "独立维护"
                        )}
                      </td>
                      <td>
                        {outcomes[e.outcome]}{" "}
                        {e.reason_code && (reasons[e.reason_code] ?? "查看详情")}
                      </td>
                      <td>{e.latency_ms == null ? "—" : e.latency_ms + " 毫秒"}</td>
                      <td>
                        <button onClick={() => inspect(e)}>原始事件</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      {entry && (
        <Dialog title="原始事件 JSON" close={() => inspect(undefined)}>
          <button onClick={() => navigator.clipboard.writeText(JSON.stringify(entry, null, 2))}>
            复制
          </button>
          <pre>{JSON.stringify(entry, null, 2)}</pre>
        </Dialog>
      )}
    </section>
  );
}
