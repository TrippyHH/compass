"use client";
import { useCallback, useEffect, useState } from "react";
import { Loader2, Power, RefreshCw } from "lucide-react";
import type { WorkflowAssetPage, WorkflowAssetView } from "@/contracts/analysis-run";
import type { PagePayload } from "@/contracts/page";
import { useDocumentSession } from "@/components/shell/session-boundary";

/** 插件 → Workflow: owner-scoped asset list, read-only source, rename and status. */
export function WorkflowPages({ payload }: { payload: PagePayload }) {
  const api = useDocumentSession();
  const tenantId = payload.session.scope.tenantId;
  const workspaceId = payload.session.scope.workspaceId;
  const [items, setItems] = useState<WorkflowAssetView[]>([]);
  const [selected, setSelected] = useState<WorkflowAssetView | null>(null);
  const [name, setName] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    if (!tenantId || !workspaceId) return;
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({ tenantId, workspaceId });
      const page = await api.request<WorkflowAssetPage>(`analysis/workflows?${params.toString()}`);
      setItems(page.items);
      setSelected((current) =>
        current ? (page.items.find((item) => item.asset_id === current.asset_id) ?? null) : null,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "工作流列表加载失败。");
    } finally {
      setLoading(false);
    }
  }, [api, tenantId, workspaceId]);

  // Initial load runs in an async callback; the sync `load` helper is only for refresh.
  useEffect(() => {
    if (!tenantId || !workspaceId) return;
    let cancelled = false;
    const params = new URLSearchParams({ tenantId, workspaceId });
    void api
      .request<WorkflowAssetPage>(`analysis/workflows?${params.toString()}`)
      .then((page) => {
        if (cancelled) return;
        setItems(page.items);
        setError("");
      })
      .catch((cause) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "工作流列表加载失败。");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [api, tenantId, workspaceId]);

  async function patch(
    asset: WorkflowAssetView,
    body: { name?: string; status?: "active" | "disabled" },
  ) {
    if (!tenantId || !workspaceId) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const updated = await api.request<WorkflowAssetView>(
        `analysis/workflows/${asset.asset_id}`,
        "PATCH",
        { tenantId, workspaceId, ...body, metadata_revision: asset.metadata_revision },
        15_000,
      );
      setItems((current) =>
        current.map((item) => (item.asset_id === updated.asset_id ? updated : item)),
      );
      setSelected(updated);
      setName(updated.name);
      setNotice("已更新工作流。");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "更新失败，请重新加载。");
    } finally {
      setSaving(false);
    }
  }

  if (!tenantId || !workspaceId) {
    return <p className="muted">请先选择工作空间。</p>;
  }
  if (loading) {
    return <p className="muted">正在加载工作流…</p>;
  }
  if (error && !items.length) {
    return (
      <p role="alert" className="error">
        {error}{" "}
        <button className="secondary compact" onClick={() => void load()}>
          重试
        </button>
      </p>
    );
  }

  return (
    <section className="panel workflow-page" aria-label="我的工作流">
      <header className="workflow-page-head">
        <div>
          <p className="eyebrow">PLUGINS · WORKFLOW</p>
          <h2>我的工作流</h2>
          <p className="muted">仅当前用户、当前工作区可见；停用后不会从新一轮分析目录中加载。</p>
        </div>
        <button type="button" className="secondary compact" onClick={() => void load()}>
          <RefreshCw size={14} /> 刷新
        </button>
      </header>
      {notice && <p className="notice">{notice}</p>}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {items.length === 0 ? (
        <p className="muted">还没有保存的工作流。先在分析 Chat 生成并通过核验，再确认保存。</p>
      ) : (
        <div className="workflow-page-body">
          <ul className="workflow-list">
            {items.map((asset) => (
              <li key={asset.asset_id} data-status={asset.status}>
                <button
                  type="button"
                  className={selected?.asset_id === asset.asset_id ? "active" : ""}
                  onClick={() => {
                    setSelected(asset);
                    setName(asset.name);
                    setNotice("");
                    setError("");
                  }}
                >
                  <strong>{asset.name}</strong>
                  <small className="muted">
                    v{asset.definition_version} · {asset.status === "active" ? "已启用" : "已停用"}{" "}
                    · {asset.entry_contract}
                  </small>
                </button>
              </li>
            ))}
          </ul>
          {selected && (
            <article className="workflow-detail-panel">
              <header>
                <h3>{selected.name}</h3>
                <span className="status-pill" data-status={selected.status}>
                  {selected.status === "active" ? "已启用" : "已停用"}
                </span>
              </header>
              <label className="workflow-name">
                名称
                <input
                  value={name}
                  maxLength={80}
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              <div className="workflow-save-actions">
                <button
                  type="button"
                  className="primary compact"
                  disabled={saving || !name.trim() || name.trim() === selected.name}
                  onClick={() => void patch(selected, { name: name.trim() })}
                >
                  保存名称
                </button>
                <button
                  type="button"
                  className="secondary compact"
                  disabled={saving}
                  onClick={() =>
                    void patch(selected, {
                      status: selected.status === "active" ? "disabled" : "active",
                    })
                  }
                >
                  <Power size={13} /> {selected.status === "active" ? "停用" : "重新启用"}
                </button>
                {saving && <Loader2 size={14} className="spin" aria-label="保存中" />}
              </div>
              <dl className="workflow-meta">
                <div>
                  <dt>资产 ID</dt>
                  <dd>
                    <code>{selected.asset_id}</code>
                  </dd>
                </div>
                <div>
                  <dt>入口契约</dt>
                  <dd>{selected.entry_contract}</dd>
                </div>
                <div>
                  <dt>版本</dt>
                  <dd>
                    v{selected.definition_version} · runner {selected.runner_api_version}
                  </dd>
                </div>
                <div>
                  <dt>更新时间</dt>
                  <dd>{selected.updated_at}</dd>
                </div>
              </dl>
              <h4>只读源码</h4>
              <pre className="workflow-source">{selected.script_source}</pre>
            </article>
          )}
        </div>
      )}
    </section>
  );
}
