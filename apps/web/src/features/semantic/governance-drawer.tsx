"use client";
/**
 * 语义执行绑定、试算、双人审批、来源登记与分区发布/回滚治理抽屉（TECH_DESIGN §3.5 & §4.1）。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, Database, GitBranch, Play, RotateCcw, ShieldAlert, X } from "lucide-react";
import { UiButton } from "@/components/ui/button";
import type {
  SemanticAssetDetail,
  SemanticClient,
  SemanticReleasesView,
  SemanticReviewView,
  SemanticSourceItem,
} from "./client";

type Props = {
  open: boolean;
  initialTab: "binding" | "sources" | "releases";
  asset: SemanticAssetDetail | null;
  workspaceId: string;
  client: SemanticClient;
  onClose: () => void;
  onChanged: () => void;
};

export function SemanticGovernanceDrawer({
  open,
  initialTab,
  asset,
  workspaceId,
  client,
  onClose,
  onChanged,
}: Props) {
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  const [tab, setTab] = useState<"binding" | "sources" | "releases">(initialTab);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // 1. 绑定与试算/审批状态
  const [review, setReview] = useState<SemanticReviewView | null>(null);
  const [trialBindingId, setTrialBindingId] = useState(asset?.bindings[0]?.bindingId ?? "");
  const [trialParamsJson, setTrialParamsJson] = useState(
    '{\n  "start": "2025-11-17",\n  "end": "2025-11-24",\n  "as_of": "2026-04-01T00:00:00+08:00",\n  "filters": { "channel_id": 6 }\n}',
  );
  const [trialExpected, setTrialExpected] = useState("4459720");
  const [reviewComment, setReviewComment] = useState("");
  const [publishChannel, setPublishChannel] = useState<"stable" | "canary">("stable");
  const [expectedGen, setExpectedGen] = useState("1");

  // 2. 来源列表与新登记
  const [sources, setSources] = useState<SemanticSourceItem[]>([]);
  const [srcKind, setSrcKind] = useState<"schema" | "sql" | "bi" | "report" | "document" | "connection">("sql");
  const [srcTitle, setSrcTitle] = useState("");
  const [srcLocator, setSrcLocator] = useState("");
  const [srcVersion, setSrcVersion] = useState("v1");

  // 3. 分区发布与回滚/撤销
  const [releasesView, setReleasesView] = useState<SemanticReleasesView | null>(null);
  const [rollbackReason, setRollbackReason] = useState("");

  const loadSources = useCallback(async () => {
    try {
      const res = await client.listSources();
      setSources(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载来源列表失败。");
    }
  }, [client]);

  const loadReleases = useCallback(async () => {
    try {
      const res = await client.listReleases();
      setReleasesView(res);
      const tenantPart = res.partitions.find((p) => p.kind === "tenant") ?? res.partitions[0];
      if (tenantPart) setExpectedGen(String(tenantPart.generation));
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载发布历史失败。");
    }
  }, [client]);

  const loadReview = useCallback(async () => {
    if (!asset) return;
    try {
      const res = await client.reviewRevision(asset.currentVersion.versionId);
      setReview(res);
    } catch {
      setReview(null);
    }
  }, [asset, client]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    openerRef.current = document.activeElement as HTMLElement | null;
    if (asset) {
      void client
        .reviewRevision(asset.currentVersion.versionId)
        .then((res) => {
          if (active) setReview(res);
        })
        .catch(() => {
          if (active) setReview(null);
        });
    }
    void client
      .listSources()
      .then((res) => {
        if (active) setSources(res.items);
      })
      .catch(() => {});
    void client
      .listReleases()
      .then((res) => {
        if (!active) return;
        setReleasesView(res);
        const tenantPart = res.partitions.find((p) => p.kind === "tenant") ?? res.partitions[0];
        if (tenantPart) setExpectedGen(String(tenantPart.generation));
      })
      .catch(() => {});
    const timer = window.setTimeout(() => closeBtnRef.current?.focus(), 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
      if (openerRef.current?.isConnected) openerRef.current.focus();
    };
  }, [open, asset, client]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  async function runAction(fn: () => Promise<void>, successMessage: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await fn();
      setNotice(successMessage);
      onChanged();
      await Promise.all([loadReview(), loadReleases(), loadSources()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "治理操作失败。");
    } finally {
      setBusy(false);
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
      <aside className="semantic-drawer" role="dialog" aria-modal="true" aria-label="语义治理与发布控制台">
        <header className="semantic-drawer-head">
          <div>
            <strong style={{ fontSize: "1.05rem" }}>语义治理、试算与发布</strong>
            {asset && (
              <span className="semantic-code">
                当前资产：{asset.currentVersion.name}（{asset.code} · v{asset.currentVersion.versionNo}）
              </span>
            )}
          </div>
          <button ref={closeBtnRef} type="button" className="icon-button" aria-label="关闭治理抽屉" onClick={onClose}>
            <X size={18} />
          </button>
        </header>

        <div className="semantic-drawer-body">
          <div className="semantic-filter-tabs" role="group" aria-label="治理模块切换">
            {asset && (
              <button
                type="button"
                className="semantic-tab"
                aria-pressed={tab === "binding"}
                onClick={() => setTab("binding")}
              >
                绑定试算与双审批
              </button>
            )}
            <button
              type="button"
              className="semantic-tab"
              aria-pressed={tab === "sources"}
              onClick={() => setTab("sources")}
            >
              来源登记（{sources.length}）
            </button>
            <button
              type="button"
              className="semantic-tab"
              aria-pressed={tab === "releases"}
              onClick={() => setTab("releases")}
            >
              分区发布与回滚
            </button>
          </div>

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

          {/* 标签 1：绑定试算与双审批 */}
          {tab === "binding" && asset && (
            <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
              <section aria-label="执行绑定与真实只读库试算">
                <h3 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>工作区执行绑定与试算</h3>
                {asset.bindings.length === 0 ? (
                  <p style={{ color: "var(--muted)", fontSize: "0.875rem" }}>
                    当前版本在本工作区尚未登记执行绑定（仅提供语义定义说明）。
                  </p>
                ) : (
                  <>
                    <div className="semantic-field" style={{ marginBottom: "10px" }}>
                      <label htmlFor="gov-binding-select">选择执行绑定</label>
                      <select
                        id="gov-binding-select"
                        value={trialBindingId}
                        onChange={(e) => setTrialBindingId(e.target.value)}
                      >
                        {asset.bindings.map((b) => (
                          <option key={b.bindingId} value={b.bindingId}>
                            {b.mode} · {b.status} · {b.sourceLocator || b.bindingId.slice(0, 8)}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="semantic-form-grid">
                      <div className="semantic-field semantic-field-full">
                        <label htmlFor="gov-trial-params">试算参数 JSON（传给受管只读连接）</label>
                        <textarea
                          id="gov-trial-params"
                          className="semantic-mono"
                          rows={5}
                          value={trialParamsJson}
                          onChange={(e) => setTrialParamsJson(e.target.value)}
                        />
                      </div>
                      <div className="semantic-field">
                        <label htmlFor="gov-trial-expected">独立预期基准值</label>
                        <input
                          id="gov-trial-expected"
                          className="semantic-mono"
                          value={trialExpected}
                          onChange={(e) => setTrialExpected(e.target.value)}
                        />
                      </div>
                      <div className="semantic-field" style={{ justifyContent: "flex-end" }}>
                        <UiButton
                          variant="primary"
                          busy={busy}
                          disabled={!trialBindingId}
                          onClick={() =>
                            void runAction(async () => {
                              const params = JSON.parse(trialParamsJson) as Record<string, unknown>;
                              const res = await client.trialBinding(trialBindingId, {
                                params,
                                expectedValue: trialExpected.trim(),
                              });
                              if (!res.trialReceipt?.passed) {
                                throw new Error(
                                  `试算未匹配预期值：实测 ${String(res.trialReceipt?.actualValue)}（状态 ${String(res.trialReceipt?.actualStatus)}）`,
                                );
                              }
                            }, "真实只读库试算通过并已留存试算回执。")
                          }
                        >
                          <Play size={15} aria-hidden="true" />
                          执行受管试算
                        </UiButton>
                      </div>
                    </div>
                  </>
                )}
              </section>

              <section aria-label="双审批与发布流转">
                <h3 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>三权分立审批流转</h3>
                {review && (
                  <p style={{ margin: "0 0 8px", fontSize: "0.85rem", color: "var(--muted)" }}>
                    版本状态：<strong>{review.status}</strong> · 可送审：
                    {review.canSubmit ? "是" : "否（存在阻断项）"} · 下游依赖：
                    {review.impact.dependentAssets.length}
                  </p>
                )}
                <div className="semantic-form-grid">
                  <div className="semantic-field semantic-field-full">
                    <label htmlFor="gov-comment">审批 / 退回 / 发布备注</label>
                    <input
                      id="gov-comment"
                      value={reviewComment}
                      onChange={(e) => setReviewComment(e.target.value)}
                      placeholder="请填写评审结论或发布说明"
                    />
                  </div>
                  <div className="semantic-field">
                    <label htmlFor="gov-channel">发布通道</label>
                    <select
                      id="gov-channel"
                      value={publishChannel}
                      onChange={(e) => setPublishChannel(e.target.value as "stable" | "canary")}
                    >
                      <option value="stable">稳定版（stable）</option>
                      <option value="canary">灰度版（canary）</option>
                    </select>
                  </div>
                  <div className="semantic-field">
                    <label htmlFor="gov-gen">分区预期代数（CAS）</label>
                    <input
                      id="gov-gen"
                      className="semantic-mono"
                      value={expectedGen}
                      onChange={(e) => setExpectedGen(e.target.value)}
                    />
                  </div>
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "8px", marginTop: "12px" }}>
                  <UiButton
                    variant="secondary"
                    busy={busy}
                    onClick={() =>
                      void runAction(async () => {
                        await client.submitRevision(
                          asset.currentVersion.versionId,
                          asset.currentVersion.contentHash,
                          trialBindingId || null,
                          reviewComment || "提交双审批",
                        );
                      }, "已提交进入业务审批。")
                    }
                  >
                    提交送审
                  </UiButton>
                  <UiButton
                    variant="secondary"
                    busy={busy}
                    onClick={() =>
                      void runAction(async () => {
                        await client.approveBusiness(asset.currentVersion.versionId, reviewComment || "业务口径核准");
                      }, "已完成业务审批。")
                    }
                  >
                    业务审批通过
                  </UiButton>
                  <UiButton
                    variant="secondary"
                    busy={busy}
                    onClick={() =>
                      void runAction(async () => {
                        await client.approveData(asset.currentVersion.versionId, reviewComment || "数据绑定与试算核准");
                      }, "已完成数据审批。")
                    }
                  >
                    数据审批通过
                  </UiButton>
                  <UiButton
                    variant="danger"
                    busy={busy}
                    onClick={() =>
                      void runAction(async () => {
                        await client.returnRevision(asset.currentVersion.versionId, reviewComment || "请补充核对后重新送审");
                      }, "已退回修订。")
                    }
                  >
                    退回草稿
                  </UiButton>
                  <UiButton
                    variant="primary"
                    busy={busy}
                    onClick={() =>
                      void runAction(async () => {
                        await client.publishRevision(asset.currentVersion.versionId, {
                          expectedGeneration: Number(expectedGen || 0),
                          channel: publishChannel,
                          ...(publishChannel === "canary"
                            ? { audience: { workspaceIds: [workspaceId] } }
                            : {}),
                          note: reviewComment || undefined,
                        });
                      }, `已发布至 ${publishChannel} 清单。`)
                    }
                  >
                    <GitBranch size={15} aria-hidden="true" />
                    确认发布
                  </UiButton>
                </div>
              </section>
            </div>
          )}

          {/* 标签 2：语义来源登记 */}
          {tab === "sources" && (
            <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
              <section aria-label="登记新语义来源">
                <h3 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>登记语义口径来源</h3>
                <div className="semantic-form-grid">
                  <div className="semantic-field">
                    <label htmlFor="src-kind">来源类型</label>
                    <select
                      id="src-kind"
                      value={srcKind}
                      onChange={(e) => setSrcKind(e.target.value as typeof srcKind)}
                    >
                      <option value="sql">SQL 模板</option>
                      <option value="schema">表结构 Schema</option>
                      <option value="document">口径文档</option>
                      <option value="bi">BI 看板</option>
                      <option value="report">经营报告</option>
                      <option value="connection">受管数据连接</option>
                    </select>
                  </div>
                  <div className="semantic-field">
                    <label htmlFor="src-version">来源版本</label>
                    <input id="src-version" value={srcVersion} onChange={(e) => setSrcVersion(e.target.value)} />
                  </div>
                  <div className="semantic-field semantic-field-full">
                    <label htmlFor="src-title">来源标题</label>
                    <input
                      id="src-title"
                      value={srcTitle}
                      onChange={(e) => setSrcTitle(e.target.value)}
                      placeholder="如：零售经营分析标准口径手册 2025Q4"
                    />
                  </div>
                  <div className="semantic-field semantic-field-full">
                    <label htmlFor="src-locator">来源定位（表路径/文档标识）</label>
                    <input
                      id="src-locator"
                      className="semantic-mono"
                      value={srcLocator}
                      onChange={(e) => setSrcLocator(e.target.value)}
                      placeholder="如：retail_course.channel_product_daily"
                    />
                  </div>
                </div>
                <div style={{ marginTop: "10px" }}>
                  <UiButton
                    variant="primary"
                    busy={busy}
                    disabled={!srcTitle.trim() || !srcLocator.trim()}
                    onClick={() =>
                      void runAction(async () => {
                        await client.registerSource({
                          sourceKind: srcKind,
                          title: srcTitle.trim(),
                          locator: srcLocator.trim(),
                          sourceVersion: srcVersion.trim() || "v1",
                        });
                        setSrcTitle("");
                        setSrcLocator("");
                      }, "已登记语义来源。")
                    }
                  >
                    <Database size={15} aria-hidden="true" />
                    登记来源
                  </UiButton>
                </div>
              </section>

              <section aria-label="已登记来源清单">
                <h3 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>已登记来源（{sources.length}）</h3>
                <div className="semantic-checklist" style={{ maxHeight: "300px" }}>
                  {sources.map((s) => (
                    <div key={s.sourceId} style={{ padding: "8px", borderBottom: "1px solid var(--border)" }}>
                      <strong>{s.title}</strong>
                      <span className="semantic-code">
                        {s.sourceKind} · {s.locator} · {s.sourceVersion}
                      </span>
                    </div>
                  ))}
                  {sources.length === 0 && (
                    <p style={{ margin: "8px", color: "var(--muted)", fontSize: "0.85rem" }}>暂无已登记来源。</p>
                  )}
                </div>
              </section>
            </div>
          )}

          {/* 标签 3：分区发布历史、回滚与撤销 */}
          {tab === "releases" && releasesView && (
            <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
              <div className="semantic-field">
                <label htmlFor="rel-reason">回滚 / 撤销原因</label>
                <input
                  id="rel-reason"
                  value={rollbackReason}
                  onChange={(e) => setRollbackReason(e.target.value)}
                  placeholder="必填：记录回滚或实时撤销原因"
                />
              </div>
              {releasesView.partitions.map((p) => (
                <div
                  key={p.partitionScopeId}
                  style={{
                    padding: "12px",
                    border: "1px solid var(--border)",
                    borderRadius: "10px",
                    background: "var(--canvas)",
                  }}
                >
                  <strong>{p.displayName}（{p.kind}）</strong>
                  <span className="semantic-code">
                    当前代数 G{p.generation} · 稳定指针 {p.stableReleaseId?.slice(0, 8) ?? "无"} · 灰度指针{" "}
                    {p.canaryReleaseId?.slice(0, 8) ?? "无"}
                  </span>
                </div>
              ))}
              <div className="semantic-checklist" style={{ maxHeight: "340px" }}>
                {releasesView.releases.map((r) => {
                  const part = releasesView.partitions.find((p) => p.partitionScopeId === r.partitionScopeId);
                  return (
                    <div
                      key={r.releaseId}
                      style={{
                        padding: "10px",
                        borderBottom: "1px solid var(--border)",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: "8px",
                        flexWrap: "wrap",
                      }}
                    >
                      <div>
                        <strong>
                          G{r.generation} · {r.channel === "canary" ? "灰度" : "稳定"}
                        </strong>{" "}
                        {r.revoked && (
                          <span className="semantic-badge" data-tone="danger">
                            已撤销
                          </span>
                        )}
                        <span className="semantic-code">
                          {r.manifestHash.slice(0, 12)} · {r.note || "无备注"}
                        </span>
                      </div>
                      <div style={{ display: "flex", gap: "6px" }}>
                        {!r.revoked && part && (
                          <>
                            <UiButton
                              variant="secondary"
                              busy={busy}
                              onClick={() =>
                                void runAction(async () => {
                                  await client.rollbackRelease({
                                    partitionScopeId: r.partitionScopeId,
                                    targetReleaseId: r.releaseId,
                                    expectedGeneration: part.generation,
                                    reason: rollbackReason.trim() || `回切至 G${r.generation}`,
                                  });
                                }, `已生成新一代清单并回切至 G${r.generation}。`)
                              }
                            >
                              <RotateCcw size={14} aria-hidden="true" />
                              回切至此版
                            </UiButton>
                            <UiButton
                              variant="danger"
                              busy={busy}
                              onClick={() =>
                                void runAction(async () => {
                                  await client.revokeTarget({
                                    partitionScopeId: r.partitionScopeId,
                                    targetKind: "release",
                                    targetId: r.releaseId,
                                    reason: rollbackReason.trim() || `撤销发布 G${r.generation}`,
                                  });
                                }, `已实时撤销发布 G${r.generation}。`)
                              }
                            >
                              <ShieldAlert size={14} aria-hidden="true" />
                              撤销
                            </UiButton>
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        <footer className="semantic-drawer-foot">
          <span style={{ fontSize: "0.85rem", color: "var(--muted)" }}>
            治理变更遵循三权分立与 CAS 代数并发控制
          </span>
          <UiButton variant="secondary" onClick={onClose}>
            关闭
          </UiButton>
        </footer>
      </aside>
    </div>
  );
}
