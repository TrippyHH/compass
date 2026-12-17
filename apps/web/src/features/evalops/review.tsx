import { useState, useRef } from "react";
import { ArrowUpRight, ChevronRight } from "lucide-react";
import { AnalysisMarkdown } from "@/components/analysis-markdown";
import { UiButton } from "@/components/ui/button";
import { UiCodeBlock } from "@/components/ui/code-block";
import type { EvalReview, EvalSource } from "@/contracts/evalops";
import { FeatureFacts } from "./facts";
import { formatTime, label, labels, incomplete } from "./fields";

function unavailable(status: string) {
  return label(
    {
      not_delivered: "未交付",
      not_collected: "未采集",
      forbidden: "无权查看",
      unavailable: "来源暂不可用，请重试。",
      expired: "来源已过期",
      available: "未采集",
    },
    status,
  );
}

function Timeline({ review, timeZone }: { review: EvalReview; timeZone: string }) {
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const steps = review.timeline_status === "available" ? review.timeline : [];
  const receipt = steps.findIndex((t) => t.kind === "receipt");
  const timeline = useRef<HTMLOListElement>(null);
  const all = steps.length > 0 && steps.every((_, i) => expanded.has(i));
  function toggle(i: number) {
    const updated = new Set(expanded);
    if (updated.has(i)) updated.delete(i);
    else updated.add(i);
    setExpanded(updated);
  }
  function focusReceipt() {
    setExpanded(new Set(expanded).add(receipt));
    const button = timeline.current?.children.item(receipt)?.querySelector("button");
    button?.focus();
    button?.scrollIntoView({ block: "start" });
  }
  return (
    <>
      <section className="eval-section">
        <div className="eval-line">
          <h3>最终回答</h3>
          {receipt >= 0 && (
            <UiButton variant="quiet" className="eval-end" onClick={focusReceipt}>
              查看查询回执
            </UiButton>
          )}
        </div>
        {review.answer_status === "available" && review.answer ? (
          <AnalysisMarkdown embedded source={review.answer} />
        ) : (
          <p className="eval-muted">{unavailable(review.answer_status)}</p>
        )}
      </section>
      <section className="eval-section">
        <div className="eval-line">
          <h3>推理与执行过程</h3>
          {steps.length > 0 && (
            <UiButton
              className="eval-end"
              variant="quiet"
              onClick={() => setExpanded(all ? new Set() : new Set(steps.map((_, i) => i)))}
            >
              {all ? "全部收起" : "全部展开"}
            </UiButton>
          )}
        </div>
        {steps.length ? (
          <ol className="eval-timeline" ref={timeline}>
            {steps.map((step, i) => (
              <li key={i}>
                <button type="button" aria-expanded={expanded.has(i)} onClick={() => toggle(i)}>
                  <span>{i + 1}</span>
                  <span>
                    <strong>{step.title}</strong>
                    <small>
                      {formatTime(step.at, timeZone)} · {step.run_id}
                    </small>
                  </span>
                  <ChevronRight size={16} aria-hidden="true" />
                </button>
                {expanded.has(i) &&
                  (["tool", "receipt", "query", "sql", "tool_call", "tool_result"].includes(
                    step.kind,
                  ) ? (
                    <UiCodeBlock title={step.title} code={step.detail} />
                  ) : (
                    <p className="eval-text">{step.detail || "未采集"}</p>
                  ))}
              </li>
            ))}
          </ol>
        ) : (
          <p className="eval-muted">{unavailable(review.timeline_status)}</p>
        )}
      </section>
    </>
  );
}

export function Review({
  source,
  review,
  reason,
  timeZone,
  retry,
  admission = false,
  preview = false,
}: {
  source: EvalSource;
  review: EvalReview | null;
  reason?: string | null;
  timeZone: string;
  retry: () => void;
  admission?: boolean;
  preview?: boolean;
}) {
  const [showFacts, setFacts] = useState(false);
  const [access, setAccess] = useState(false);
  if (source.source_ref.kind !== "run") return <p role="alert">来源已失效。</p>;
  const failed =
    review?.answer_status === "unavailable" || review?.timeline_status === "unavailable";
  // 只允许跳往 Web 重新获准的站内来源入口。
  const url = review?.source_url;
  const safeUrl = url?.startsWith("/t/") && !url.includes("\\") ? url : null;
  return (
    <>
      <div className="eval-line">
        <span className="eval-tag">业务运行</span>
        <span className="eval-tag">{labels.status[source.outcome.status]}</span>
        <span className="eval-muted">
          {formatTime(source.outcome.ended_at, timeZone)} · {timeZone}
        </span>
        {admission && (
          <span className="eval-tag" data-tone={incomplete(source) ? "B" : "P0"}>
            {incomplete(source) ? "可入库但有缺项" : "可入库"}
          </span>
        )}
        {!preview && <span className="eval-tag">金标待标注</span>}
      </div>
      <p className="eval-id">{source.source_ref.task_id}</p>
      <p className="eval-question">{source.question}</p>
      <div className="eval-line eval-toggle">
        <UiButton variant="quiet" aria-pressed={!showFacts} onClick={() => setFacts(false)}>
          回答与过程
        </UiButton>
        <UiButton variant="quiet" aria-pressed={showFacts} onClick={() => setFacts(true)}>
          样本特征
        </UiButton>
        {!preview &&
          (safeUrl ? (
            <a className="eval-end" href={safeUrl} target="_blank" rel="noreferrer">
              查看来源 <ArrowUpRight size={16} aria-hidden="true" />
            </a>
          ) : (
            <UiButton variant="quiet" className="eval-end" onClick={() => setAccess(true)}>
              查看来源
            </UiButton>
          ))}
      </div>
      {reason && (
        <p role="status" className="eval-message">
          {reason}
        </p>
      )}
      {access && !safeUrl && !reason && (
        <p role="status">
          {review?.timeline_status === "forbidden"
            ? "你没有查看原始轨迹的权限。"
            : review?.timeline_status === "expired"
              ? "来源已过期。"
              : "来源暂不可用，请重试。"}
        </p>
      )}
      {(failed || (!review && !reason)) && (
        <div className="eval-line eval-error" role="alert">
          部分来源暂不可用。
          <UiButton variant="secondary" onClick={retry}>
            重试
          </UiButton>
        </div>
      )}
      <div hidden={showFacts}>
        {review && <Timeline review={review} timeZone={timeZone} />}
        {source.outcome.reason && (
          <p className="eval-muted">结束原因 · {label(labels.reason, source.outcome.reason)}</p>
        )}
        {source.outcome.result_refs?.length ? (
          <p className="eval-id">结果引用 · {source.outcome.result_refs.join("、")}</p>
        ) : null}
      </div>
      <div hidden={!showFacts}>
        {incomplete(source) && (
          <p className="eval-muted">
            {preview ? "部分选题特征未知，仍可入库。" : "部分选题特征未知，可单独筛选。"}
          </p>
        )}
        <FeatureFacts source={source} timeZone={timeZone} />
      </div>
    </>
  );
}
