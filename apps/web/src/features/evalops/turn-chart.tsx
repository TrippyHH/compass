import { BarChart } from "echarts/charts";
import { use as registerCharts } from "echarts/core";
import { EChart } from "@/features/contextops/charts";

registerCharts([BarChart]);

export function TurnChart({
  buckets,
  total,
  selected,
  choose,
}: {
  buckets: [string, number][];
  total: number;
  selected?: string;
  choose?: (label: string) => void;
}) {
  if (!total || !buckets.length) return <p className="eval-muted">暂无样本可统计</p>;
  const columns = buckets.map(([label, count]) => {
    const share = Math.round((count * 100) / total) + "%";
    return { label, count, share, description: label + "，" + count + " 条，占 " + share };
  });
  // 绘图区和原生按钮共用类目边界，每个轮数在窄屏至少保留一个完整触控区。
  const left = Math.max(28, String(total).length * 8 + 12);
  return (
    <div className="sets-turn-chart">
      <div className="sets-turn-plot" style={{ minWidth: left + columns.length * 48 }}>
        <EChart
          height={168}
          label={"历史对话轮数分布，" + columns.map((c) => c.description).join("。")}
          option={{
            animation: false,
            grid: { left, right: 0, top: 42, bottom: 28, outerBoundsMode: "none" },
            xAxis: {
              type: "category",
              data: columns.map((c) => c.label),
              boundaryGap: true,
              axisTick: { show: false },
              axisLine: { lineStyle: { color: "var(--border)" } },
              axisLabel: { interval: 0, color: "var(--ink)" },
            },
            yAxis: {
              type: "value",
              min: 0,
              minInterval: 1,
              splitNumber: 3,
              axisLabel: { color: "var(--muted)", fontSize: 11 },
              splitLine: { lineStyle: { color: "var(--border)", type: "dashed", opacity: 0.65 } },
            },
            series: [
              {
                type: "bar",
                silent: true,
                barWidth: "48%",
                barMaxWidth: 52,
                barMinHeight: 3,
                itemStyle: { color: "var(--focus-ring)", borderRadius: [4, 4, 0, 0] },
                label: {
                  show: true,
                  position: "top",
                  distance: 4,
                  rich: {
                    count: { color: "var(--ink)", fontSize: 13, fontWeight: 600, lineHeight: 17 },
                    share: { color: "var(--muted)", fontSize: 11, lineHeight: 15 },
                  },
                },
                data: columns.map(({ count, share }) => ({
                  value: count,
                  label: { formatter: "{count|" + count + " 条}\n{share|" + share + "}" },
                })),
              },
            ],
          }}
        />
        {choose && (
          <div className="sets-turn-actions" style={{ left }}>
            {columns.map(({ label, description }) => (
              <button
                key={label}
                type="button"
                aria-label={description}
                aria-pressed={selected === label}
                onClick={() => choose(label)}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
