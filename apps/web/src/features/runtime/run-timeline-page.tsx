"use client";

import { useRef, useState } from "react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type { PagePayload } from "@/contracts/page";
import type { components } from "@/generated/api";

type Timeline = components["schemas"]["RunTimelineView"];
const reason = { initial: "首次领取", lease_takeover: "租约接管", resumed: "恢复执行" };

export function RunTimelinePage({ payload }: { payload: PagePayload }) {
  const api = useDocumentSession();
  const { tenantId, workspaceId } = payload.session.scope;
  const [input, setInput] = useState("");
  const [timeline, setTimeline] = useState<Timeline>();
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const revision = useRef(0);

  async function query(id: string, previous?: Timeline) {
    if (!tenantId || !workspaceId) return;
    const version = ++revision.current;
    setBusy(true);
    setNotice("");
    if (!previous) setTimeline(undefined);
    const params = new URLSearchParams({
      tenantId,
      workspaceId,
      after: String(previous?.next_cursor ?? 0),
    });
    try {
      const result = await api.request<Timeline>(
        `analysis/runs/${encodeURIComponent(id)}/timeline?${params}`,
      );
      // 查询切换后忽略迟到响应，续读仅追加已确认游标之后的事件。
      if (version !== revision.current) return;
      setTimeline({ ...result, events: [...(previous?.events ?? []), ...result.events] });
      if (!result.events.length) setNotice("已读到最新事件。");
    } catch (error) {
      if (version === revision.current) {
        setTimeline(undefined);
        setNotice(error instanceof Error ? error.message : "读取运行时间线失败。");
      }
    } finally {
      if (version === revision.current) setBusy(false);
    }
  }

  return (
    <section className="panel" aria-busy={busy}>
      <h2>运行任务</h2>
      <form
        className="actions"
        onSubmit={(event) => {
          event.preventDefault();
          void query(input.trim());
        }}
      >
        <label>
          运行 ID
          <input required value={input} onChange={(event) => setInput(event.target.value)} />
        </label>
        <button disabled={!workspaceId || !tenantId || busy}>查询时间线</button>
      </form>
      <p role="status">{busy ? "正在读取时间线…" : notice}</p>
      {timeline && (
        <>
          <p>
            运行 {timeline.run_id} · {timeline.status}
          </p>
          <p>
            请求 {timeline.request_id} · 受理于{" "}
            {new Date(timeline.accepted_at).toLocaleString("zh-CN")}
          </p>
          <h3>执行尝试</h3>
          {timeline.attempts.length === 0 ? (
            <p>尚未领取。</p>
          ) : (
            <ol>
              {timeline.attempts.map((attempt) => (
                <li key={attempt.attempt_id}>
                  {reason[attempt.reason]} · 租约版本 {attempt.epoch} · {attempt.status} ·{" "}
                  {attempt.attempt_id} {attempt.error_code}
                </li>
              ))}
            </ol>
          )}
          <h3>事件</h3>
          <ol>
            {timeline.events.map((event) => (
              <li key={event.seq}>
                #{event.seq} · {new Date(event.recorded_at).toLocaleString("zh-CN")} · {event.type}{" "}
                {event.status} {event.error_code}
                <div className="muted">
                  {[
                    ["尝试", event.attempt_id],
                    ["Trace", event.trace_id],
                    ["模型调用", event.model_call_id],
                    ["步骤", event.step_id],
                    ["工具调用", event.tool_call_id],
                    ["待核对动作", event.action_id],
                    ["节点", event.node_id],
                    ["父节点", event.parent_node_id],
                  ]
                    .filter(([, value]) => value)
                    .map(([label, value]) => `${label} ${value}`)
                    .join(" · ")}
                </div>
              </li>
            ))}
          </ol>
          <button
            className="secondary"
            disabled={busy}
            onClick={() => void query(timeline.run_id, timeline)}
          >
            读取后续事件
          </button>
        </>
      )}
    </section>
  );
}
