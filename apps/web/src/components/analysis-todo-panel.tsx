"use client";

import { Check, ChevronDown, Circle, CircleAlert, CircleMinus } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import type { RunAutonomyAction } from "@/contracts/analysis-run";

const labels: Record<RunAutonomyAction["items"][number]["goal"], string> = {
  channel_summary: "比较渠道实付金额",
  product_breakdown: "分析商品贡献",
};
const statusLabels = {
  pending: "待处理",
  failed: "查询未通过",
  verified: "已完成",
  skipped: "已跳过",
  active: "进行中",
};

function todoLabel(item: RunAutonomyAction["items"][number], showScope: boolean) {
  const label = labels[item.goal];
  if (!showScope) return label;
  const { period, compareTo, channelCode } = item;
  return `${label}${channelCode ? ` · ${channelCode}` : ""} · ${period.start} / ${compareTo.start}`;
}

export function planResolved(plan: RunAutonomyAction) {
  return (
    plan.items.length > 0 &&
    plan.items.every((item) => item.status === "verified" || item.status === "skipped")
  );
}

export function AnalysisTodoPanel({
  plan,
  onFocusReturn,
}: {
  plan: RunAutonomyAction;
  onFocusReturn: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [hiddenVersion, setHiddenVersion] = useState<number>();
  const panel = useRef<HTMLElement>(null);
  const listId = useId();
  const resolved = planResolved(plan);
  const selected = plan.items.find((item) => item.id === plan.selectedTodoId);
  const complete = plan.items.filter((item) => item.status === "verified").length;
  const headline = resolved
    ? "计划已完成"
    : selected
      ? todoLabel(selected, plan.items.filter((item) => item.goal === selected.goal).length > 1)
      : "准备执行计划";
  const currentStatus = resolved ? "已完成" : selected ? "进行中" : "待处理";

  useEffect(() => {
    if (!resolved) return;
    const timeout = window.setTimeout(() => {
      if (panel.current?.contains(document.activeElement)) onFocusReturn();
      setHiddenVersion(plan.planVersion);
    }, 1100);
    return () => window.clearTimeout(timeout);
  }, [resolved, plan.planVersion, onFocusReturn]);

  if (!plan.items.length || (resolved && hiddenVersion === plan.planVersion)) return null;

  return (
    <section ref={panel} className="analysis-todo" aria-label="分析计划" data-complete={resolved}>
      <button
        type="button"
        className="analysis-todo-toggle"
        onClick={() => setExpanded((previous) => !previous)}
        aria-expanded={expanded}
        aria-controls={listId}
        aria-label={expanded ? "折叠分析计划" : "展开分析计划"}
      >
        {resolved ? (
          <Check size={16} aria-hidden="true" />
        ) : (
          <Circle size={14} aria-hidden="true" />
        )}
        <span
          className="analysis-todo-headline"
          data-active={!!selected && !resolved}
          role="status"
        >
          <span className="analysis-todo-sr-only">{currentStatus}，</span>
          {headline}
        </span>
        <span
          className="analysis-todo-count"
          aria-label={`已完成 ${complete} 项，共 ${plan.items.length} 项`}
        >
          {complete}/{plan.items.length}
        </span>
        <ChevronDown size={16} aria-hidden="true" />
      </button>
      <ul className="analysis-todo-items" id={listId} hidden={!expanded}>
        {plan.items.map((item) => {
          const status = item.id === plan.selectedTodoId ? "active" : item.status;
          const Icon =
            status === "verified"
              ? Check
              : status === "failed"
                ? CircleAlert
                : status === "skipped"
                  ? CircleMinus
                  : Circle;
          return (
            <li key={item.id} data-status={status}>
              <Icon size={15} aria-hidden="true" />
              <span className="analysis-todo-label" title={todoLabel(item, true)}>
                {todoLabel(item, true)}
              </span>
              <span className="analysis-todo-status">{statusLabels[status]}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
