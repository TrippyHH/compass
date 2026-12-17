import { useEffect, useRef, useState } from "react";
import { byKey } from "@/contracts/evalops-query";
import type { EvalPool } from "@/contracts/evalops";
import type { Filter, Picks } from "./fields";

export function Distribution({
  pool,
  filters,
  picks,
  update,
}: {
  pool?: EvalPool;
  filters: Filter[];
  picks: Picks;
  update: (key: string, value: string) => void;
}) {
  const [key, select] = useState("status");
  const dimension = useRef<HTMLSelectElement>(null);
  const filtering = useRef(false);
  useEffect(() => {
    if (!pool || !filtering.current) return;
    filtering.current = false;
    if (document.activeElement === document.body) dimension.current?.focus();
  }, [pool]);
  if (!pool?.total || !pool.distributions.length) return null;
  const active = pool.distributions.find((d) => d.key === key) ?? pool.distributions[0];
  const filter = filters.find((f) => f.key === active.key);
  return (
    <section className="eval-distribution" aria-label="样本分布">
      <div>
        <label>
          样本分布
          <select
            ref={dimension}
            aria-label="分布维度"
            value={active.key}
            onChange={(event) => select(event.target.value)}
          >
            {pool.distributions.map((d) => (
              <option key={d.key} value={d.key}>
                {d.title}
              </option>
            ))}
          </select>
        </label>
        <small>
          命中 {pool.total} 条 · {filter ? "点击分布条筛选" : "按全部命中统计"}
        </small>
        {byKey.get(active.key)?.multiple && <small>一条样本可计入多个分组</small>}
      </div>
      <ul className="eval-buckets" key={active.key} aria-label={active.title + "分布"}>
        {active.buckets.map(({ label, count, percent }) => {
          const selected = picks[active.key] === label;
          const content = (
            <>
              <span className="eval-clip" title={label}>
                {label}
              </span>
              <strong>{count}</strong>
              <small>{percent && percent < 0.1 ? "<0.1" : Math.round(percent * 10) / 10}%</small>
              <span className="eval-bar" aria-hidden="true">
                <i style={{ width: percent + "%" }} />
              </span>
            </>
          );
          return (
            <li key={label} data-label={label}>
              {filter?.options.includes(label) ? (
                <button
                  type="button"
                  className="eval-bucket"
                  aria-label={`${active.title} · ${label}，${count} 条`}
                  aria-pressed={selected}
                  title={`${selected ? "移除" : "筛选"}${active.title} · ${label}`}
                  onClick={() => {
                    filtering.current = true;
                    update(active.key, selected ? "" : label);
                  }}
                >
                  {content}
                </button>
              ) : (
                <div className="eval-bucket">{content}</div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
