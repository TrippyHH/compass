import { Chart } from "./Chart";
import charts from "../../content/application-charts.json";
export function ApplicationChart({ id }) {
  const chart = charts[id];
  if (!chart) return null;
  const values = chart.rows.map((r) => {
    const numbers = r.label.match(/[\d.]+/g)?.map(Number) || [0];
    return numbers.length === 2 ? numbers : [0, numbers[0]];
  });
  const option = {
    tooltip: {
      trigger: "axis",
      formatter: (items) => {
        const r = chart.rows[items[0].dataIndex];
        return `${r.name}: ${r.label}`;
      },
    },
    grid: { left: 20, right: 95, top: 20, bottom: 30, containLabel: true },
    xAxis: {
      type: "value",
      min: 0,
      ...(chart.unit.startsWith("百分比") ? { max: 100 } : {}),
      splitLine: { show: false },
    },
    yAxis: {
      type: "category",
      data: chart.rows.map((r) => r.name),
      inverse: true,
      axisLabel: { width: 130, overflow: "break" },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    series: [
      {
        type: "bar",
        stack: "range",
        silent: true,
        itemStyle: { color: "transparent" },
        data: values.map((v) => v[0]),
      },
      {
        type: "bar",
        stack: "range",
        barMaxWidth: 24,
        colorBy: "data",
        data: values.map((v) => v[1] - v[0]),
        label: {
          show: true,
          position: "right",
          formatter: (p) => chart.rows[p.dataIndex].label,
        },
      },
    ],
  };
  return (
    <figure className="application-chart">
      <h4>{chart.title}</h4>
      <p>{chart.unit}</p>
      <Chart
        option={option}
        height={190}
        label={`${chart.title}：${chart.rows.map((r) => r.name + " " + r.label).join("；")}`}
      />
      <figcaption>
        {chart.caption.replace("斜线为原文所报区间", "悬浮条为原文所报区间")}
      </figcaption>
      <details>
        <summary>数据</summary>
        <table>
          <thead>
            <tr>
              <th>方案 / 样本</th>
              <th>报告值</th>
            </tr>
          </thead>
          <tbody>
            {chart.rows.map((r) => (
              <tr key={r.name}>
                <td>{r.name}</td>
                <td>{r.label}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
