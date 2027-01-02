"use client";
import { useState, useEffect, useRef } from "react";
import { init, use as registerCharts } from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent, LegendComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
import type { Overview } from "@/contracts/memory-ops";
import { kinds } from "@/features/memory";
import { pct } from "./shared";
registerCharts([
  BarChart,
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  SVGRenderer,
]);

function Trends({ rows }: { rows: Overview["trends_30d"] }) {
  const node = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const chart = init(node.current!, undefined, { renderer: "svg" });
    const labels = {
      long_term: "长期",
      mid_term: "中期",
      added: "新增",
      replaced: "替代",
      expired: "到期",
      deleted: "删除",
    };
    chart.setOption({
      animation: false,
      color: ["#205648", "#62a28c", "#ad7436", "#6682a1", "#ba6b49", "#9f4b4b"],
      tooltip: { trigger: "axis" },
      legend: { bottom: 0 },
      grid: { top: 18, left: 36, right: 24, bottom: 76 },
      xAxis: { type: "category", data: rows.map((r) => r.day.slice(5)) },
      yAxis: { type: "value", minInterval: 1 },
      series: Object.entries(labels).map(([key, name], i) => ({
        name,
        type: i < 2 ? "line" : "bar",
        stack: i < 2 ? undefined : "流转",
        data: rows.map((r) => r[key as keyof typeof labels]),
      })),
    });
    const resize = new ResizeObserver(() => chart.resize());
    resize.observe(node.current!);
    return () => {
      resize.disconnect();
      chart.dispose();
    };
  }, [rows]);
  return <div ref={node} style={{ height: 310 }} aria-label="近 30 天分层存量和资产流转趋势" />;
}
const rules: Record<string, string> = {
  long_term: "持续生效，直至纠正或遗忘",
  mid_term: "有效期结束后退出，按历史时点仍可查",
  recent: "来自近期对话，不计入持久资产",
  user_preference: "个人规则优先于推断",
  decision_trace: "归因需要当期事实复核",
  entity_alias: "别名只在对应主体内解释",
  analytical_heuristic: "历史经验只作分析线索",
  business_exception: "只在例外窗口内参考",
  action_tracking: "有明确期限的行动记录",
};
const tiers = ["recent", "mid_term", "long_term"];
const titles = ["近期提问", "中期记忆", "长期记忆"];
const outline =
  "M197 28 C162 0 120 15 109 44 Q58 36 49 86 C9 92 4 145 27 164 C3 201 32 239 70 235 C77 268 125 278 146 259 Q193 288 200 250 Q210 279 253 257 C298 280 324 246 330 227 C379 233 395 192 373 162 C402 129 378 88 348 84 Q335 33 290 43 Q256 2 202 28Z";
export function Water({ data, choose }: { data: Overview; choose: (key: string) => void }) {
  const [trend, switchTo] = useState(false),
    [hot, point] = useState("");
  const w = data.waterline,
    h = data.health;
  const layer = (key: string) =>
    Object.keys(kinds).includes(key)
      ? ["business_exception", "action_tracking"].includes(key)
        ? "mid_term"
        : "long_term"
      : key;
  const group = layer(hot);
  const total = w.long_term + w.mid_term;
  const boundary = total ? Math.max(115, Math.min(205, 75 + (185 * w.mid_term) / total)) : 150;
  const metrics: Record<string, string | number> = {
    long_term: w.long_term,
    mid_term: w.mid_term,
    recent: data.recent?.mean_items?.toFixed(1) ?? "—",
  };
  function select(key: string) {
    if (key !== "recent") choose(key);
  }
  function card(key: string) {
    const name = titles[tiers.indexOf(key)] ?? kinds[key as keyof typeof kinds];
    const preview = w.samples[key] ?? Object.keys(w.samples).find((k) => layer(k) === key);
    return (
      <button
        type="button"
        className="mo-kind"
        key={key}
        data-active={hot === key}
        onMouseEnter={() => point(key)}
        onFocus={() => point(key)}
        onBlur={() => point("")}
        onClick={() => select(key)}
      >
        <span>{name}</span>
        <b>{metrics[key] ?? w.types[key] ?? 0}</b>
        {hot === key && (
          <small>
            {rules[key]}
            <br />
            {key === "recent"
              ? "缓存命中 " + pct(data.recent?.hit_rate)
              : (w.samples[key] ?? (preview ? w.samples[preview] : "暂无样本"))}
          </small>
        )}
      </button>
    );
  }
  return (
    <section className="mo-panel mo-stock">
      <header>
        <h2>记忆水位图</h2>
        <div className="mo-row">
          <button aria-pressed={!trend} onClick={() => switchTo(false)}>
            当前水位
          </button>
          <button aria-pressed={trend} onClick={() => switchTo(true)}>
            30 天趋势
          </button>
        </div>
      </header>
      {trend ? (
        <Trends rows={data.trends_30d} />
      ) : (
        <div className="mo-levels" onMouseLeave={() => point("")}>
          <div>
            {[
              "long_term",
              "user_preference",
              "decision_trace",
              "entity_alias",
              "analytical_heuristic",
            ].map(card)}
          </div>
          <svg viewBox="-16 0 430 282" role="group" aria-label="分层记忆水位">
            <defs>
              <clipPath id="mo-outline">
                <path d={outline} />
              </clipPath>
              {["#8badbb", "#53b6a2", "#165844"].map((color, i) => (
                <linearGradient key={color} x2="0" y2="1" id={"mo-fill-" + i}>
                  <stop stopColor={color} stopOpacity=".6" />
                  <stop offset="1" stopColor={color} />
                </linearGradient>
              ))}
            </defs>
            <path d={outline} fill="white" stroke="#47816e" strokeWidth="2" />
            {tiers.map((k, i) => {
              const from = [8, 77, boundary][i],
                to = [77, boundary, 275][i];
              return (
                <g
                  key={k}
                  clipPath="url(#mo-outline)"
                  tabIndex={0}
                  role="button"
                  aria-label={titles[i]}
                  onKeyDown={(e) => {
                    if (["Enter", " "].includes(e.key)) {
                      e.preventDefault();
                      select(k);
                    }
                  }}
                  onMouseEnter={() => point(k)}
                  onFocus={() => point(k)}
                  onClick={() => select(k)}
                  data-lit={group === k}
                >
                  <rect
                    x="0"
                    width="400"
                    y={from}
                    height={to - from}
                    fill={"url(#mo-fill-" + i + ")"}
                  />
                  <text
                    x="200"
                    textAnchor="middle"
                    y={(from + to) / 2 + 6}
                    fill={i === 2 ? "white" : "#153e35"}
                    fontSize="16"
                    fontWeight="600"
                  >
                    {titles[i]} ·{" "}
                    {i === 0
                      ? metrics[k]
                      : total
                        ? Math.round((Number(metrics[k]) * 100) / total) + "%"
                        : 0}
                  </text>
                </g>
              );
            })}
            <g fill="none" stroke="#fff" strokeOpacity=".55" strokeWidth="2" pointerEvents="none">
              <path d="M198 26 Q185 54 204 68 M113 43 Q94 82 135 93 T103 147 Q73 153 68 122 T25 114 M52 176 Q83 167 92 195 T147 221 Q184 220 179 249 M362 175 Q326 167 310 199 T273 215 M293 44 Q330 72 289 93 T324 143 Q336 109 371 122 M154 146 Q191 128 206 153 T251 146 M237 204 Q196 178 160 203" />
            </g>
            {group && (
              <path
                className="mo-pointer"
                d={
                  "M" +
                  (group === "long_term" ? 115 : 286) +
                  " " +
                  (group === "recent"
                    ? 52
                    : group === "mid_term"
                      ? (boundary + 77) / 2
                      : (boundary + 275) / 2) +
                  " L" +
                  (group === "long_term" ? -16 : 414) +
                  " " +
                  (group === "long_term"
                    ? 30 +
                      55 *
                        [
                          "long_term",
                          "user_preference",
                          "decision_trace",
                          "entity_alias",
                          "analytical_heuristic",
                        ].indexOf(hot)
                    : 33 +
                      70 *
                        ["recent", "mid_term", "business_exception", "action_tracking"].indexOf(
                          hot,
                        ))
                }
                fill="none"
                stroke="#ba8136"
                strokeWidth="2.5"
              />
            )}
          </svg>
          <div>
            {["recent", "mid_term", "business_exception", "action_tracking"].map(card)}
            <small>近期提问按人均统计 · 缓存命中 {pct(data.recent?.hit_rate)}</small>
          </div>
        </div>
      )}
      <div className="mo-four">
        <span>
          7 天临期 <b>{w.expiring}</b>
        </span>
        <span>
          向量覆盖 <b>{pct(h.coverage)}</b>
        </span>
        <span>
          30 天未命中 <b>{pct(h.dormant)}</b>
        </span>
        <span>
          已确认冲突 <b>{h.conflicts}</b>
        </span>
      </div>
      <small>
        7 天写入拦截　
        {Object.entries(h.blocks)
          .map(
            ([k, v]) =>
              ((
                ({
                  poison_blocked: "不可信内容",
                  authority_protected: "人工规则保护",
                  quota_exceeded: "超额",
                  revoked_by_user: "防重抽",
                  quarantined: "已隔离",
                }) as Record<string, string>
              )[k] ?? "其他") +
              " " +
              v,
          )
          .join(" · ") || "暂无拦截"}
      </small>
    </section>
  );
}
