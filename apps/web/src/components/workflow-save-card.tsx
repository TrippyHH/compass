"use client";

import { useState } from "react";
import type { AnalysisRunScope } from "@/client/analysis-run";
import { ApiError } from "@/client/request-scope";
import type { components } from "@/generated/api";
import { AppLink } from "./shell/app-link";
import { useDocumentSession } from "./shell/session-boundary";

type Draft = components["schemas"]["WorkflowDraftView"];
type Asset = components["schemas"]["WorkflowAssetView"];

export function WorkflowSaveCard({
  draftId,
  scope,
  pluginHref,
  onSaved,
}: {
  draftId: string;
  scope: AnalysisRunScope;
  pluginHref?: string;
  onSaved: (assetId: string) => void;
}) {
  const api = useDocumentSession();
  const [draft, setDraft] = useState<Draft>();
  const [asset, setAsset] = useState<Asset>();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const [error, setError] = useState("");
  const query = new URLSearchParams(scope);
  const path = `analysis/workflows/drafts/${encodeURIComponent(draftId)}`;
  const options = { retainOnNotFound: true };

  async function open() {
    setBusy(true);
    setError("");
    try {
      const detail = await api.request<Draft>(`${path}?${query}`, "GET", undefined, options);
      setDraft(detail);
      setName(detail.name);
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.status === 404
          ? "保存邀请已失效，请重新运行分析。"
          : "暂时无法打开工作流详情，请重试。",
      );
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (!draft || !name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const saved = await api.request<Asset>(
        `${path}/confirm?${query}`,
        "POST",
        { name: name.trim() },
        options,
      );
      setAsset(saved);
      onSaved(saved.assetId);
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.status === 404
          ? "保存邀请已失效，请重新运行分析。"
          : "工作流保存失败，请重试。",
      );
    } finally {
      setBusy(false);
    }
  }

  if (dismissed) return null;
  return (
    <section className="analysis-workflow-panel" aria-label="保存工作流">
      {asset ? (
        <p role="status">
          已保存「{asset.name}」。
          {pluginHref && (
            <AppLink href={pluginHref} target="_blank" rel="noopener noreferrer">
              在新标签页打开插件 → Workflow
            </AppLink>
          )}
        </p>
      ) : (
        <>
          <strong>要把本次编排保存为可复用的工作流吗？</strong>
          <p>保存后可以选择新的日期运行同一段脚本。</p>
          {draft ? (
            <div className="analysis-workflow-detail">
              <label>
                工作流名称
                <input
                  value={name}
                  maxLength={80}
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              <p>入口契约 {draft.entryContract}</p>
              <p>
                本次查询参数（结束日不含） · 基准期 {draft.args.baseline.start} 至{" "}
                {draft.args.baseline.end} · 本期 {draft.args.current.start} 至{" "}
                {draft.args.current.end}
              </p>
              <details>
                <summary>查看查询结论</summary>
                <p className="analysis-workflow-summary">{draft.summary}</p>
              </details>
              <details open>
                <summary>查看编排脚本</summary>
                <pre>
                  <code>{draft.scriptSource}</code>
                </pre>
              </details>
              <button type="button" disabled={busy || !name.trim()} onClick={() => void confirm()}>
                确认保存为工作流
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="secondary compact"
              disabled={busy}
              onClick={() => void open()}
            >
              查看工作流详情
            </button>
          )}{" "}
          <button
            type="button"
            className="secondary compact"
            disabled={busy}
            onClick={() => setDismissed(true)}
          >
            暂不保存
          </button>
          {error && <p role="alert">{error}</p>}
        </>
      )}
    </section>
  );
}
