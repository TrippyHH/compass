"use client";

import { useEffect, useState } from "react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type { PagePayload } from "@/contracts/page";
import type { components } from "@/generated/api";

type Usage = components["schemas"]["RunUsageView"];
const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

export function RunUsagePage({ payload }: { payload: PagePayload }) {
  const api = useDocumentSession();
  const { tenantId, workspaceId } = payload.session.scope;
  const mode = payload.page.id === "runs-budget" ? "budget" : "queue";
  const [hours, setHours] = useState(24);
  const [revision, refresh] = useState(0);
  const [sample, setSample] = useState<{ key: string; usage?: Usage; error?: string }>();
  const key = `${tenantId}:${workspaceId}:${hours}:${revision}`;

  useEffect(() => {
    if (!tenantId || !workspaceId) return;
    const query = new URLSearchParams({ tenantId, workspaceId, hours: String(hours) });
    let live = true;
    // 切换工作区或时间窗口时，旧请求的结果不能覆盖新视图。
    void api.request<Usage>(`analysis/usage?${query}`).then(
      (usage) => {
        if (live) setSample({ key, usage });
      },
      (cause: unknown) => {
        if (live)
          setSample({
            key,
            error: cause instanceof Error ? cause.message : "暂时无法读取运行用量。",
          });
      },
    );
    return () => {
      live = false;
    };
  }, [api, key, hours, tenantId, workspaceId]);

  const current = sample?.key === key ? sample : undefined;
  const usage = current?.usage;
  const estimated = usage?.estimated_cost_micros;
  const wait = usage?.first_claim_mean_wait_ms;
  return (
    <section className="panel" aria-busy={!!tenantId && !!workspaceId && !current}>
      <div className="section-heading">
        <div>
          <h2>{payload.page.title}</h2>
          <p className="muted">当前工作区用量，队列与并发配额由租户共享。</p>
        </div>
        <div className="actions">
          <label>
            统计窗口
            <select value={hours} onChange={(event) => setHours(Number(event.target.value))}>
              <option value={1}>最近 1 小时</option>
              <option value={24}>最近 24 小时</option>
              <option value={168}>最近 7 天</option>
            </select>
          </label>
          <button className="secondary" onClick={() => refresh((value) => value + 1)}>
            刷新
          </button>
        </div>
      </div>
      {!tenantId || !workspaceId ? (
        <p role="status">请选择工作区。</p>
      ) : current?.error ? (
        <p role="alert">{current.error}</p>
      ) : !usage ? (
        <p role="status">正在读取运行用量…</p>
      ) : mode === "queue" ? (
        <dl className="form-grid">
          <div>
            <dt>待执行</dt>
            <dd>{usage.queued} 条</dd>
          </div>
          <div>
            <dt>占用执行槽</dt>
            <dd>{usage.occupied} 个</dd>
          </div>
          <div>
            <dt>等待审批</dt>
            <dd>{usage.waiting} 条</dd>
          </div>
          <div>
            <dt>租户排队上限</dt>
            <dd>{usage.tenant_queue_limit} 条</dd>
          </div>
          <div>
            <dt>租户并发上限</dt>
            <dd>{usage.tenant_concurrent_limit} 个</dd>
          </div>
          <div>
            <dt>首次领取</dt>
            <dd>{usage.first_claim_count} 次</dd>
          </div>
          <div>
            <dt>平均排队时延</dt>
            <dd>{wait == null ? "暂无样本" : `${number.format(wait)} 毫秒`}</dd>
          </div>
          <div>
            <dt>累计占槽时长</dt>
            <dd>{number.format(usage.occupied_slot_seconds)} 秒</dd>
          </div>
        </dl>
      ) : (
        <dl className="form-grid">
          <div>
            <dt>模型调用</dt>
            <dd>{number.format(usage.model_calls)} 次</dd>
          </div>
          <div>
            <dt>已记录 Token</dt>
            <dd>{number.format(usage.known_tokens)}</dd>
          </div>
          <div>
            <dt>用量未确认的调用</dt>
            <dd>{number.format(usage.unknown_usage_calls)} 次</dd>
          </div>
          <div>
            <dt>已记录用量的费用估算</dt>
            <dd>{estimated == null ? "未配置估算费率" : `${number.format(estimated)} 微单位`}</dd>
          </div>
        </dl>
      )}
    </section>
  );
}
