"use client";
/**
 * Chat 回答下方的主动建议指标保存卡（TECH_DESIGN §4.3）。
 *
 * 职责：
 * - 经 GET /api/web/v1/analysis/runs/{runId}/semantic-results 读取本轮模型提名的至多 3 项可复用指标；
 * - 逐项展示名称、口径、一行公式与复用理由，支持多选「保存所选」或「暂不保存」；
 * - 逐项独立提交、幂等防重，单项失败时保留勾选允许单独重试。
 */
import { useEffect, useMemo, useState } from "react";
import { BookmarkPlus, CheckCircle2, XCircle } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { UiButton } from "@/components/ui/button";
import {
  createSemanticClient,
  type SemanticResultSuggestion,
  type SemanticScopeParams,
} from "./client";

export function SemanticResultActions({
  runId,
  scope,
}: {
  runId: string;
  scope: SemanticScopeParams;
}) {
  const api = useDocumentSession();
  const client = useMemo(() => createSemanticClient(api, scope), [api, scope]);

  const [items, setItems] = useState<SemanticResultSuggestion[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [itemErrors, setItemErrors] = useState<Record<string, string>>({});
  const [dismissedAll, setDismissedAll] = useState(false);

  useEffect(() => {
    let active = true;
    void client
      .listRunSemanticResults(runId)
      .then((res) => {
        if (!active) return;
        const visible = (res.items ?? []).slice(0, 3);
        setItems(visible);
        setSelected(new Set(visible.filter((i) => i.status === "active").map((i) => i.offerId)));
      })
      .catch(() => {
        // 未启用语义建议或已过期时静默隐藏卡片，不干扰主回答阅读
      });
    return () => {
      active = false;
    };
  }, [client, runId]);

  if (dismissedAll || items.length === 0) return null;

  const activeItems = items.filter((item) => item.status === "active");

  function toggle(offerId: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(offerId)) next.delete(offerId);
      else next.add(offerId);
      return next;
    });
  }

  async function saveSelected() {
    const targets = activeItems.filter((item) => selected.has(item.offerId));
    if (targets.length === 0) return;
    setBusy(true);
    const nextErrors: Record<string, string> = { ...itemErrors };
    const updatedMap = new Map<string, SemanticResultSuggestion>();

    for (const item of targets) {
      try {
        const res = await client.actOnRunSemanticResult(runId, {
          offerId: item.offerId,
          action: "save",
          requestKey: `save:${runId}:${item.offerId}`,
        });
        delete nextErrors[item.offerId];
        updatedMap.set(item.offerId, {
          ...item,
          status: "saved",
          savedAssetId: res.assetId ?? item.savedAssetId,
          savedVersionId: res.versionId ?? item.savedVersionId,
        });
      } catch (err) {
        nextErrors[item.offerId] = err instanceof Error ? err.message : "保存草稿失败，可点击重试。";
      }
    }

    setItemErrors(nextErrors);
    setItems((prev) => prev.map((it) => updatedMap.get(it.offerId) ?? it));
    setBusy(false);
  }

  async function dismissRemaining() {
    setBusy(true);
    for (const item of activeItems) {
      try {
        await client.actOnRunSemanticResult(runId, {
          offerId: item.offerId,
          action: "dismiss",
        });
      } catch {
        // 忽略单项暂不保存失败，直接收起本地提示
      }
    }
    setBusy(false);
    setDismissedAll(true);
  }

  return (
    <section className="semantic-chat-card" aria-label="可沉淀为语义指标的建议">
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
        <strong style={{ display: "flex", alignItems: "center", gap: "6px" }}>
          <BookmarkPlus size={17} aria-hidden="true" />
          发现可复用的经营指标（最多 3 项）
        </strong>
        <span style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
          保存后将以个人草稿进入「指标口径」，不直接发布
        </span>
      </div>

      <div className="semantic-choice-list">
        {items.map((item) => {
          const f = (item.fields ?? {}) as Record<string, unknown>;
          const title = String(f.name || "未命名指标");
          const summary = String(f.summary || "");
          const formula = String(f.formula || "");
          const isSaved = item.status === "saved";
          const isChecked = selected.has(item.offerId);
          return (
            <label
              key={item.offerId}
              className="semantic-choice-option"
              data-selected={!isSaved && isChecked ? "true" : "false"}
            >
              {!isSaved && (
                <input
                  type="checkbox"
                  checked={isChecked}
                  disabled={busy}
                  onChange={() => toggle(item.offerId)}
                />
              )}
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                  <strong>{title}</strong>
                  {isSaved && (
                    <span className="semantic-badge" data-tone="primary">
                      <CheckCircle2 size={13} aria-hidden="true" />
                      已存为草稿
                    </span>
                  )}
                </div>
                {summary && (
                  <p style={{ margin: "4px 0 0", fontSize: "0.875rem", color: "var(--ink)" }}>{summary}</p>
                )}
                {formula && <span className="semantic-code">公式：{formula}</span>}
                {item.reuseReason && (
                  <p style={{ margin: "4px 0 0", fontSize: "0.8rem", color: "var(--muted)" }}>
                    复用场景：{item.reuseReason}
                  </p>
                )}
                {itemErrors[item.offerId] && (
                  <p style={{ margin: "4px 0 0", fontSize: "0.8rem", color: "var(--danger)" }} role="alert">
                    <XCircle size={13} aria-hidden="true" /> {itemErrors[item.offerId]}
                  </p>
                )}
              </div>
            </label>
          );
        })}
      </div>

      {activeItems.length > 0 && (
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <UiButton
            variant="primary"
            busy={busy}
            disabled={activeItems.every((i) => !selected.has(i.offerId))}
            onClick={() => void saveSelected()}
          >
            保存所选（{activeItems.filter((i) => selected.has(i.offerId)).length}）
          </UiButton>
          <UiButton variant="secondary" busy={busy} onClick={() => void dismissRemaining()}>
            暂不保存
          </UiButton>
        </div>
      )}
    </section>
  );
}
