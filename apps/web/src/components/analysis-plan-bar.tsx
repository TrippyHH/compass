"use client";
import { useId, useRef, useState } from "react";
import { AlertTriangle, Check, ChevronDown, Circle, Loader2, SkipForward } from "lucide-react";
import type { PlanItemStatus, PlanView } from "@/contracts/analysis-run";

const STATUS_LABEL: Record<PlanItemStatus, string> = {
  pending: "待执行",
  in_progress: "执行中",
  completed: "已完成",
  skipped: "已跳过",
  failed: "未通过",
};

function ItemIcon({ status }: { status: PlanItemStatus }) {
  if (status === "completed") return <Check size={13} aria-hidden />;
  if (status === "in_progress") return <Loader2 size={13} className="spin" aria-hidden />;
  if (status === "skipped") return <SkipForward size={13} aria-hidden />;
  if (status === "failed") return <AlertTriangle size={13} aria-hidden />;
  return <Circle size={11} aria-hidden />;
}

/**
 * 输入框上方的计划浮条。浮层绝对定位，展开不推挤消息区和输入框；
 * 鼠标悬停、点击与键盘都可以查看完整清单，Escape 收起。
 */
export function AnalysisPlanBar({ plan }: { plan: PlanView }) {
  const [open, setOpen] = useState(false);
  const [hovered, setHovered] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  const expanded = open || hovered;
  const active = plan.items.find((item) => item.status === "in_progress");
  const completed = plan.completed;
  const total = Math.max(1, plan.total);
  const current = Math.min(plan.total, completed + (active ? 1 : 0)) || 1;
  const progress = Math.min(1, (completed + (active ? 0.5 : 0)) / total);
  const circumference = 2 * Math.PI * 8;
  const finished = plan.total > 0 && completed === plan.total;

  return (
    <div className="plan-dock" data-finished={finished}>
      <button
        ref={button}
        type="button"
        className="plan-button"
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        onFocus={() => setHovered(true)}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setHovered(false);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            setOpen(false);
            setHovered(false);
            button.current?.focus();
          }
        }}
      >
        <svg className="plan-ring" viewBox="0 0 20 20" aria-hidden>
          <circle cx="10" cy="10" r="8" className="plan-ring-track" />
          <circle
            cx="10"
            cy="10"
            r="8"
            className="plan-ring-value"
            strokeDasharray={circumference}
            strokeDashoffset={circumference * (1 - progress)}
          />
        </svg>
        <span className="plan-count">
          {finished ? "计划已完成" : `第 ${current} / ${plan.total} 步`}
        </span>
        <strong className="plan-current">
          {finished ? "全部事项已完成" : (active?.title ?? "准备下一步")}
        </strong>
        <ChevronDown size={14} className="plan-chevron" aria-hidden />
      </button>
      {expanded && (
        <div className="plan-popover" id={panelId} role="dialog" aria-label="当前执行计划">
          <header>
            <span>
              第 {current} / {plan.total} 步
            </span>
            <small className="muted">计划版本 v{plan.version}</small>
          </header>
          <ol>
            {plan.items.map((item) => (
              <li key={item.id} data-status={item.status}>
                <span className="plan-item-icon">
                  <ItemIcon status={item.status} />
                </span>
                <span className="plan-item-title">{item.title}</span>
                <small>{STATUS_LABEL[item.status]}</small>
              </li>
            ))}
          </ol>
        </div>
      )}
      <span className="visually-hidden" role="status">
        {finished
          ? "计划已完成"
          : `第 ${current} / ${plan.total} 步，${active?.title ?? "准备下一步"}`}
      </span>
    </div>
  );
}
