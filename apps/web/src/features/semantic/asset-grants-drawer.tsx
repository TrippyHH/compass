"use client";
/**
 * 「资产授权」右侧滑出抽屉（TECH_DESIGN §3.2 & §5.3）。
 *
 * 能力边界：
 * - 经 GET/POST /api/web/v1/semantic/asset-grants 读取本工作区部门、有效成员与组织实体/指标；
 * - 支持按部门（department）或按成员（member）在一个事务内批量授予或撤销所选组织资产的使用权；
 * - 仅调整资产使用可见权，不影响执行绑定与维护归属。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CheckCircle2, ShieldCheck, X } from "lucide-react";
import { UiButton } from "@/components/ui/button";
import type { SemanticAssetGrantsView, SemanticClient } from "./client";

type Props = {
  open: boolean;
  client: SemanticClient;
  onClose: () => void;
  onUpdated: () => void;
};

export function SemanticAssetGrantsDrawer({ open, client, onClose, onUpdated }: Props) {
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  const [view, setView] = useState<SemanticAssetGrantsView | null>(null);
  const [mode, setMode] = useState<"department" | "member">("department");
  const [selectedTargets, setSelectedTargets] = useState<Set<string>>(new Set());
  const [selectedAssets, setSelectedAssets] = useState<Set<string>>(new Set());
  const [assetFilter, setAssetFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await client.getAssetGrants();
      setView(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载资产授权视图失败。");
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    openerRef.current = document.activeElement as HTMLElement | null;
    void client
      .getAssetGrants()
      .then((res) => {
        if (!active) return;
        setView(res);
        setError("");
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "加载资产授权视图失败。");
      });
    const timer = window.setTimeout(() => closeBtnRef.current?.focus(), 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
      if (openerRef.current?.isConnected) openerRef.current.focus();
    };
  }, [open, client]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const activeGrantKeys = useMemo(() => {
    const set = new Set<string>();
    for (const g of view?.grants ?? []) {
      if (g.active && g.targetKind === mode) {
        set.add(`${g.targetId}:${g.assetId}`);
      }
    }
    return set;
  }, [view, mode]);

  const filteredAssets = useMemo(() => {
    const q = assetFilter.trim().toLowerCase();
    return (view?.assets ?? []).filter(
      (a) => !q || `${a.name} ${a.code} ${a.domain}`.toLowerCase().includes(q),
    );
  }, [view, assetFilter]);

  if (!open) return null;

  function toggleSet(setter: React.Dispatch<React.SetStateAction<Set<string>>>, id: string) {
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function applyBatch(active: boolean) {
    if (selectedTargets.size === 0 || selectedAssets.size === 0) {
      setError("请至少选择一个授权对象（部门或成员）和一项组织资产。");
      return;
    }
    setSubmitting(true);
    setError("");
    setNotice("");
    try {
      const res = await client.batchUpdateAssetGrants({
        mode,
        targetIds: [...selectedTargets],
        assetIds: [...selectedAssets],
        active,
      });
      setNotice(`已单事务${active ? "授予" : "撤销"} ${res.updated} 项资产使用权。`);
      await load();
      onUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "批量更新授权失败。");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="semantic-drawer-overlay"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside className="semantic-drawer" role="dialog" aria-modal="true" aria-label="批量资产使用授权">
        <header className="semantic-drawer-head">
          <div>
            <strong style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "1.05rem" }}>
              <ShieldCheck size={18} aria-hidden="true" />
              组织资产使用授权
            </strong>
            <span className="semantic-code">按部门或成员单事务批量授予 / 撤销非个人实体与指标使用权</span>
          </div>
          <button ref={closeBtnRef} type="button" className="icon-button" aria-label="关闭授权抽屉" onClick={onClose}>
            <X size={18} />
          </button>
        </header>

        <div className="semantic-drawer-body">
          {loading && <p role="status">正在读取部门、成员与组织资产…</p>}
          {error && (
            <p className="ui-notice" data-tone="danger" role="alert">
              {error}
            </p>
          )}
          {notice && (
            <p className="ui-notice" data-tone="success" role="status">
              <CheckCircle2 size={16} aria-hidden="true" /> {notice}
            </p>
          )}

          <div className="semantic-filter-tabs" role="group" aria-label="授权对象类型">
            <button
              type="button"
              className="semantic-tab"
              aria-pressed={mode === "department"}
              onClick={() => {
                setMode("department");
                setSelectedTargets(new Set());
              }}
            >
              按部门授权（{view?.departments.length ?? 0}）
            </button>
            <button
              type="button"
              className="semantic-tab"
              aria-pressed={mode === "member"}
              onClick={() => {
                setMode("member");
                setSelectedTargets(new Set());
              }}
            >
              按成员授权（{view?.members.length ?? 0}）
            </button>
          </div>

          {view && (
            <div className="semantic-grant-columns">
              <div>
                <strong style={{ display: "block", marginBottom: "8px", fontSize: "0.9rem" }}>
                  1. 选择{mode === "department" ? "目标部门" : "目标成员"}（已选 {selectedTargets.size}）
                </strong>
                <div className="semantic-checklist">
                  {mode === "department"
                    ? view.departments.map((d) => (
                        <label key={d.scopeId} className="semantic-check-row">
                          <input
                            type="checkbox"
                            checked={selectedTargets.has(d.scopeId)}
                            onChange={() => toggleSet(setSelectedTargets, d.scopeId)}
                          />
                          <span>
                            <strong>{d.displayName}</strong>
                            <span className="semantic-code">{d.departmentKey}</span>
                          </span>
                        </label>
                      ))
                    : view.members.map((m) => (
                        <label key={m.userId} className="semantic-check-row">
                          <input
                            type="checkbox"
                            checked={selectedTargets.has(m.userId)}
                            onChange={() => toggleSet(setSelectedTargets, m.userId)}
                          />
                          <span>
                            <strong>{m.displayName}</strong>
                            <span className="semantic-code">{m.loginName} · {m.roleKey}</span>
                          </span>
                        </label>
                      ))}
                  {mode === "department" && view.departments.length === 0 && (
                    <p style={{ margin: "8px", color: "var(--muted)", fontSize: "0.85rem" }}>
                      当前租户暂无部门范围。
                    </p>
                  )}
                </div>
              </div>

              <div>
                <strong style={{ display: "block", marginBottom: "8px", fontSize: "0.9rem" }}>
                  2. 选择组织实体/指标（已选 {selectedAssets.size}）
                </strong>
                <input
                  className="semantic-filter-input"
                  style={{ width: "100%", marginBottom: "8px" }}
                  value={assetFilter}
                  onChange={(e) => setAssetFilter(e.target.value)}
                  placeholder="按名称、代码或业务域筛选资产…"
                  aria-label="筛选组织资产"
                />
                <div className="semantic-checklist">
                  {filteredAssets.map((a) => {
                    const matchedCount = [...selectedTargets].filter((tid) =>
                      activeGrantKeys.has(`${tid}:${a.assetId}`),
                    ).length;
                    return (
                      <label key={a.assetId} className="semantic-check-row">
                        <input
                          type="checkbox"
                          checked={selectedAssets.has(a.assetId)}
                          onChange={() => toggleSet(setSelectedAssets, a.assetId)}
                        />
                        <span style={{ flex: 1 }}>
                          <strong>{a.name}</strong>
                          <span className="semantic-code">
                            {a.kind === "metric" ? "指标" : "实体"} · {a.code} · 默认归属 {a.usageScopeName}
                          </span>
                          {matchedCount > 0 && (
                            <span className="semantic-badge" data-tone="primary" style={{ marginTop: "4px" }}>
                              已向 {matchedCount} 个所选对象显式授权
                            </span>
                          )}
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </div>

        <footer className="semantic-drawer-foot">
          <span style={{ fontSize: "0.85rem", color: "var(--muted)" }}>
            将一次性作用于 {selectedTargets.size * selectedAssets.size} 组组合
          </span>
          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
            <UiButton variant="secondary" onClick={onClose}>
              关闭
            </UiButton>
            <UiButton
              variant="danger"
              busy={submitting}
              disabled={selectedTargets.size === 0 || selectedAssets.size === 0}
              onClick={() => void applyBatch(false)}
            >
              批量撤销
            </UiButton>
            <UiButton
              variant="primary"
              busy={submitting}
              disabled={selectedTargets.size === 0 || selectedAssets.size === 0}
              onClick={() => void applyBatch(true)}
            >
              批量授予
            </UiButton>
          </div>
        </footer>
      </aside>
    </div>
  );
}
