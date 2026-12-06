"use client";
import { useEffect, useState } from "react";
import { Check, ExternalLink, FileCode2, Loader2 } from "lucide-react";
import type { WorkflowAssetView, WorkflowDraftView } from "@/contracts/analysis-run";
import { useDocumentSession } from "./shell/session-boundary";

/**
 * Chat save offer: details are loaded on demand, and confirmation only sends a
 * name. The Agent re-reads the original draft and de-duplicates by source.
 */
export function WorkflowSaveCard({
  draftId,
  tenantId,
  workspaceId,
  onSaved,
}: {
  draftId: string;
  tenantId: string;
  workspaceId: string;
  onSaved?: (asset: WorkflowAssetView) => void;
}) {
  const api = useDocumentSession();
  const [detail, setDetail] = useState<WorkflowDraftView | null>(null);
  const [name, setName] = useState("");
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<WorkflowAssetView | null>(null);
  const [error, setError] = useState("");
  const [dismissed, setDismissed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const params = new URLSearchParams({ tenantId, workspaceId });
    void api
      .request<WorkflowDraftView>(`analysis/workflows/drafts/${draftId}?${params.toString()}`)
      .then((value) => {
        if (cancelled) return;
        setDetail(value);
        setName(value.name);
      })
      .catch((cause) => {
        if (!cancelled)
          setError(cause instanceof Error ? cause.message : "保存邀请已失效，请重新运行分析。");
      });
    return () => {
      cancelled = true;
    };
  }, [api, draftId, tenantId, workspaceId]);

  async function confirm() {
    if (!name.trim() || saving) return;
    setSaving(true);
    setError("");
    try {
      const asset = await api.request<WorkflowAssetView>(
        `analysis/workflows/drafts/${draftId}/confirm`,
        "POST",
        { tenantId, workspaceId, name: name.trim() },
        15_000,
      );
      setSaved(asset);
      onSaved?.(asset);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败，请重试。");
    } finally {
      setSaving(false);
    }
  }

  if (dismissed) return null;
  if (saved) {
    return (
      <section className="workflow-save-card" aria-label="工作流已保存">
        <Check size={16} aria-hidden />
        <div>
          <strong>已保存「{saved.name}」</strong>
          <p className="muted">后续业务问题会自动选用这个工作流，无需再次选择。</p>
        </div>
        <span className="muted">
          <ExternalLink size={13} /> 可在「插件 → Workflow」查看
        </span>
      </section>
    );
  }

  return (
    <section className="workflow-save-card" aria-label="保存工作流">
      <FileCode2 size={18} aria-hidden />
      <div className="workflow-save-body">
        <strong>要把本次编排保存为可复用的工作流吗？</strong>
        <p className="muted">
          {detail
            ? `${detail.entry_contract} · ${detail.script_source.length} 字符`
            : "正在读取保存邀请…"}
        </p>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        {detail && (
          <>
            <label className="workflow-name">
              工作流名称
              <input
                value={name}
                maxLength={80}
                onChange={(event) => setName(event.target.value)}
                disabled={saving}
              />
            </label>
            <button type="button" className="link-button" onClick={() => setOpen((v) => !v)}>
              {open ? "收起详情" : "查看工作流详情"}
            </button>
            {open && (
              <div className="workflow-detail">
                <span className="muted">入口契约：{detail.entry_contract}</span>
                <span className="muted">查询日期：{JSON.stringify(detail.args)}</span>
                <pre>{detail.script_source}</pre>
                <p className="muted">{detail.summary}</p>
              </div>
            )}
          </>
        )}
        <div className="workflow-save-actions">
          <button
            type="button"
            className="primary compact"
            onClick={() => void confirm()}
            disabled={!detail || !name.trim() || saving}
          >
            {saving ? <Loader2 size={14} className="spin" /> : <Check size={14} />} 确认保存为工作流
          </button>
          <button type="button" className="secondary compact" onClick={() => setDismissed(true)}>
            暂不保存
          </button>
        </div>
      </div>
    </section>
  );
}
