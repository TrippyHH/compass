"use client";
import { useMemo, useState } from "react";
import { RefreshCw, Activity } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type { PagePayload } from "@/contracts/page";
import type { Overview, Score } from "@/contracts/memory-ops";
import { Assets } from "./assets";
import { TracePage } from "./trace";
import { IssuesPage, Scorecard } from "./issues";
import { Water } from "./waterline";
import { type Client, useRead, useWrite, Pending, pct, Dialog } from "./shared";
import "./styles.css";

const diagnostics = {
  correction: "纠偏信号率",
  extract: "抽取缺陷率",
  conflict: "已确认冲突率",
  recall: "必要记忆漏召率",
  apply: "应用失败率",
  replay: "回放生效率",
};
function OverviewPage({ c }: { c: Client }) {
  const [series, set] = useState("baseline_100"),
    [filter, choose] = useState(""),
    [card, show] = useState<Score>();
  const { value: data, message } = useRead<Overview>(c, "overview?series=" + series);
  const { save, busy, error } = useWrite(c);
  const [result, report] = useState("");
  const k = data?.kpis;
  return (
    <>
      <header>
        <h2>记忆效果</h2>
        <div className="mo-row">
          {[
            ["baseline_100", "固定基准集"],
            ["rolling_30d", "近 30 天抽样"],
          ].map(([v, title]) => (
            <button key={v} aria-pressed={series === v} onClick={() => set(v)}>
              {title}
            </button>
          ))}
        </div>
      </header>
      {!data ? (
        <Pending message={message} retry={c.refresh} />
      ) : (
        <>
          <div className="mo-pair">
            {["记忆缺陷复发率", "记忆业务价值增益"].map((title, i) => {
              const value = k ? (i ? k.mbvg_score : (100 * k.mdrr_failed) / k.mdrr_total) : null;
              const passed = value != null && (i ? value > 0 : value <= 10);
              const points = data.history
                .slice()
                .reverse()
                .map((x) => (i ? x.mbvg : x.mdrr));
              return (
                <article className="mo-panel mo-kpi" key={i}>
                  <header>
                    <h3>{title}</h3>
                    <details>
                      <summary aria-label={title + "统计口径"}>?</summary>
                      <p>
                        {i
                          ? "100 ×（治理胜数 − 治理负数）÷ 全部盲评配对数。与关闭记忆组对照，范围 −100 至 100，须大于 0。"
                          : "分层治理组未通过回答断言的题数 ÷ 全部回归题数，包含无需记忆的对照题。目标不高于 10%。"}
                        统计取所选系列最近一次完成的评测。
                      </p>
                    </details>
                  </header>
                  <strong>
                    {value == null
                      ? "暂无批次"
                      : i
                        ? (value > 0 ? "+" : "") + Number(value.toFixed(2))
                        : pct(value)}
                  </strong>
                  {k && (
                    <span className={passed ? "mo-good" : "mo-warn"}>
                      {passed ? "达标" : "待改进"} · {k.mdrr_total} 题
                    </span>
                  )}
                  {points.length > 1 && (
                    <svg className="mo-spark" viewBox="0 0 144 44" aria-label="近期评测趋势">
                      <polyline
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        points={points
                          .map((v, j) =>
                            [
                              (j * 144) / (points.length - 1),
                              42 - ((v ?? 0) + (i ? 100 : 0)) * (i ? 0.2 : 0.4),
                            ].join(","),
                          )
                          .join(" ")}
                      />
                    </svg>
                  )}
                  <footer>
                    <small>{k?.version_label ?? "写入评测后显示"}</small>
                    <button disabled={!k} onClick={() => k && show(k)}>
                      {i ? "盲评样例" : "三组对照"}
                    </button>
                  </footer>
                </article>
              );
            })}
          </div>
          {card && (
            <Dialog wide title="对照与盲评" close={() => show(undefined)}>
              <Scorecard score={card} />
            </Dialog>
          )}
          <Water
            data={data}
            choose={(v) => {
              choose(v);
              document.getElementById("mo-assets")?.scrollIntoView({ block: "start" });
            }}
          />
          <section className="mo-panel">
            <header>
              <h2>分环节诊断</h2>
              <button
                disabled={busy}
                onClick={async () => {
                  const res = await save<{
                    skipped?: string;
                    expired: number;
                    hits: number;
                    signals: number;
                    consolidations: string[];
                  }>("maintenance/run", {
                    tasks: ["expire", "sync_hits", "consolidate", "diagnose"],
                  });
                  if (res)
                    report(
                      res.skipped
                        ? "维护正在进行"
                        : "本轮到期 " +
                            res.expired +
                            " 条，更新命中 " +
                            res.hits +
                            " 条，整合 " +
                            res.consolidations.length +
                            " 组，诊断信号 " +
                            res.signals +
                            " 项。",
                    );
                }}
              >
                {busy ? "巡检中…" : "运行维护与巡检"}
              </button>
            </header>
            {(result || error) && <p role="status">{error || result}</p>}
            <div className="mo-six">
              {Object.entries(diagnostics).map(([key, name]) => (
                <div key={key}>
                  {name}
                  <strong>{pct(data.stage_diagnostics[key])}</strong>
                  <small>{data.offline_metrics.includes(key) ? "离线评测" : "工作区统计"}</small>
                </div>
              ))}
            </div>
          </section>
        </>
      )}
      <IssuesPage c={c} compact />
      <Assets c={c} filter={filter} reset={() => choose("")} />
    </>
  );
}
export function MemoryOps({
  payload,
  tenantId,
  workspaceId,
}: {
  payload: PagePayload;
  tenantId: string;
  workspaceId: string;
}) {
  const api = useDocumentSession();
  const request = useMemo(() => api.request.bind(api), [api]);
  const [revision, set] = useState(0),
    [motion, toggle] = useState(true);
  const c: Client = {
    request,
    scope: new URLSearchParams({ tenantId, workspaceId }).toString(),
    revision,
    refresh: () => set((r) => r + 1),
    href: (key) => payload.session.navigation.find((n) => n.id === "memory-" + key)?.href ?? "",
  };
  return (
    <div className="mo" data-motion={motion}>
      <header className="mo-head">
        <h2>
          <Activity aria-hidden size={21} />
          {payload.page.title}
        </h2>
        <div className="mo-row">
          <button aria-pressed={motion} onClick={() => toggle(!motion)}>
            动效{motion ? "开启" : "关闭"}
          </button>
          <button onClick={c.refresh}>
            <RefreshCw size={14} />
            刷新
          </button>
        </div>
      </header>
      {payload.page.id === "memory-overview" ? (
        <OverviewPage c={c} />
      ) : payload.page.id === "memory-trace" ? (
        <TracePage c={c} />
      ) : (
        <IssuesPage c={c} />
      )}
    </div>
  );
}
