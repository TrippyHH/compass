import { useEffect, useRef, useState } from "react";
export function Chart({ option, label, height = 280 }) {
  const ref = useRef(null),
    [error, setError] = useState(false);
  useEffect(() => {
    let gone = false,
      chart,
      observer;
    import("./echarts-runtime")
      .then((ec) => {
        if (gone) return;
        const css = getComputedStyle(document.documentElement);
        const color = (n) => css.getPropertyValue(n).trim();
        chart = ec.init(ref.current, null, { renderer: "svg" });
        chart.setOption({
          color: [color("--chart-1"), color("--chart-2")],
          textStyle: {
            fontFamily: css.getPropertyValue("--font-sans"),
            color: color("--foreground"),
          },
          animation: !matchMedia("(prefers-reduced-motion: reduce)").matches,
          aria: { enabled: true, decal: { show: true } },
          ...option,
        });
        observer = new ResizeObserver(() => chart.resize());
        observer.observe(ref.current);
      })
      .catch(() => setError(true));
    return () => {
      gone = true;
      observer?.disconnect();
      chart?.dispose();
    };
  }, [option]);
  return (
    <div
      className="chart"
      role="img"
      aria-label={label}
      style={{ height }}
      ref={ref}
    >
      {error && <p>图表加载失败，数据见下表。</p>}
    </div>
  );
}
export function barOption(names, series, unit = "") {
  return {
    tooltip: { trigger: "axis", valueFormatter: (v) => `${v ?? "—"}${unit}` },
    legend: { bottom: 0 },
    grid: { left: 12, right: 32, top: 12, bottom: 50, containLabel: true },
    xAxis: {
      type: "value",
      axisLabel: { formatter: `{value}${unit}` },
      splitLine: { show: false },
    },
    yAxis: {
      type: "category",
      data: names,
      axisLabel: { width: 130, overflow: "break" },
      inverse: true,
      axisLine: { show: false },
      axisTick: { show: false },
    },
    series: series.map((s) => ({
      ...s,
      type: "bar",
      barMaxWidth: 20,
      label: {
        show: true,
        position: "right",
        formatter: (p) => (p.value == null ? "" : `${p.value}${unit}`),
      },
    })),
  };
}
