"use client";
import { useEffect, useRef } from "react";
import { init, use as registerCharts } from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
import type { components } from "@/generated/api";

registerCharts([
  BarChart,
  LineChart,
  GridComponent,
  LegendComponent,
  TooltipComponent,
  SVGRenderer,
]);
type Card = components["schemas"]["DashboardCard"];

export default function Chart({ card }: { card: Card }) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const chart = init(node, undefined, { renderer: "svg" });
    const dual = card.type === "dual_axis_combo";
    const stacked = card.type === "stacked_composition";
    const labels = card.series.map((p) => p.label);
    const amounts = card.series.map((p) => p.value * (card.format === "percent" ? 100 : 1));
    // 白名单配置完全由 UI 构造。禁用 HTML 提示框，所有标签均按文本渲染。
    chart.setOption({
      animation: false,
      color: ["#266659", "#b35c27", "#516eac", "#8a5997", "#388187", "#9b7932"],
      tooltip: { trigger: "axis", renderMode: "richText", confine: true },
      grid: { top: 40, left: 12, right: 16, bottom: 40, containLabel: true },
      legend: { show: dual || stacked, bottom: 0, type: "scroll" },
      xAxis: stacked
        ? { type: "value", max: 100, axisLabel: { formatter: "{value}%" } }
        : {
            type: "category",
            data: labels,
            axisLabel: { hideOverlap: true, width: 75, overflow: "truncate" },
          },
      yAxis: stacked
        ? { type: "category", data: ["占比"] }
        : [
            { type: "value", name: card.unit, axisLabel: { hideOverlap: true } },
            ...(dual
              ? [
                  {
                    type: "value",
                    name: card.secondary === "net_roi" ? "净 ROI (%)" : "比率",
                    splitLine: { show: false },
                  },
                ]
              : []),
          ],
      series: stacked
        ? card.series.map((p) => ({
            name: p.label,
            type: "bar",
            stack: "total",
            data: [p.share ?? (100 * p.value) / (card.value || 1)],
            barMaxWidth: 40,
          }))
        : [
            { name: card.unit, type: dual ? "bar" : "line", data: amounts, barMaxWidth: 46 },
            ...(dual
              ? [
                  {
                    name: card.secondary === "net_roi" ? "净 ROI (%)" : "比率",
                    type: "line",
                    yAxisIndex: 1,
                    data: card.series.map((p) =>
                      p.secondary == null
                        ? null
                        : p.secondary * (card.secondary === "net_roi" ? 100 : 1),
                    ),
                  },
                ]
              : []),
          ],
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(node);
    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [card]);
  const first = card.series[0],
    last = card.series.at(-1);
  return (
    <div
      className="da-chart"
      ref={host}
      role="img"
      aria-label={
        card.title +
        "，" +
        (first && last
          ? first.label + " " + first.value + " 至 " + last.label + " " + last.value + card.unit
          : "暂无数据")
      }
    />
  );
}
