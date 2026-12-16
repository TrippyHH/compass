"use client";
/**
 * 语义资产右侧滑出详情与编辑抽屉（支持实体、术语、指标查看、沿关系跳转、保存立即生效与归档）。
 *
 * 交互不变量（docs/ui-style-guide.md & TECH_DESIGN §3.2）：
 * - 支持 Esc 关闭、关闭时自动恢复焦点至打开前元素；
 * - 维护关联跳转返回栈，可从术语 -> 指标 -> 实体连续浏览并原路返回；
 * - 写操作前展示审阅信息并锁定提交态防止重复提交；归档采用二次确认避免误操作。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, CheckCircle2, Link2, Plus, Trash2, X } from "lucide-react";
import { UiButton } from "@/components/ui/button";
import type {
  SemanticAssetDetail,
  SemanticAssetKind,
  SemanticClient,
  SemanticScopeItem,
} from "./client";

const KIND_LABELS: Record<SemanticAssetKind, string> = {
  entity: "实体",
  term: "术语",
  metric: "指标",
};

const STATUS_LABELS: Record<string, string> = {
  published: "已发布",
  draft: "草稿",
  pending_business: "待业务审批",
  pending_data: "待数据审批",
  approved: "待发布",
  returned: "已退回",
  superseded: "已替代",
  archived: "已归档",
};

type DrawerProps = {
  open: boolean;
  mode: "create" | "detail";
  assetId: string | null;
  client: SemanticClient;
  scopes: SemanticScopeItem[];
  onClose: () => void;
  onChanged: () => void;
  onOpenGovernance: (detail: SemanticAssetDetail) => void;
};

export function SemanticAssetDrawer({
  open,
  mode,
  assetId,
  client,
  scopes,
  onClose,
  onChanged,
  onOpenGovernance,
}: DrawerProps) {
  const openerRef = useRef<HTMLElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  const [navStack, setNavStack] = useState<string[]>([]);
  const [activeId, setActiveId] = useState<string | null>(assetId);
  const [detail, setDetail] = useState<SemanticAssetDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [archiveReason, setArchiveReason] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // 表单字段（新建与编辑复用同一表单契约，抽屉以 key 挂载自动初始化默认值）
  const defaultMaintainScope = scopes.find((s) => s.canMaintain)?.scopeId ?? scopes[0]?.scopeId ?? "";
  const defaultUsageScope = scopes.find((s) => s.kind === "tenant")?.scopeId ?? defaultMaintainScope;
  const [kind, setKind] = useState<SemanticAssetKind>("metric");
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [domain, setDomain] = useState("sales");
  const [unit, setUnit] = useState("cny_cent");
  const [ownerScopeId, setOwnerScopeId] = useState(defaultMaintainScope);
  const [usageScopeId, setUsageScopeId] = useState(defaultUsageScope);
  const [summary, setSummary] = useState("");
  const [aliasesText, setAliasesText] = useState("");
  const [definitionJson, setDefinitionJson] = useState(
    '{\n  "formula": "",\n  "grain": "tenant_day",\n  "eventTimeField": "report_date",\n  "additivity": "additive"\n}',
  );
  const [note, setNote] = useState("");

  const applyDetailToForm = useCallback((res: SemanticAssetDetail) => {
    setDetail(res);
    setKind(res.kind);
    setCode(res.code);
    setName(res.currentVersion.name);
    setDomain(res.domain);
    setUnit(res.currentVersion.unit ?? "");
    setOwnerScopeId(res.ownerScopeId);
    setUsageScopeId(res.currentVersion.usageScopeId);
    setSummary(res.currentVersion.summary);
    setAliasesText(res.aliases.map((a) => a.text).join("、"));
    setDefinitionJson(JSON.stringify(res.currentVersion.definition ?? {}, null, 2));
    setNote("");
  }, []);

  const loadAsset = useCallback(
    async (targetId: string) => {
      setLoading(true);
      setError("");
      setNotice("");
      setConfirmArchive(false);
      try {
        const res = await client.getAsset(targetId);
        applyDetailToForm(res);
      } catch (err) {
        setError(err instanceof Error ? err.message : "加载资产详情失败。");
      } finally {
        setLoading(false);
      }
    },
    [client, applyDetailToForm],
  );

  // 打开抽屉时记录焦点并异步加载资产详情；关闭时恢复焦点
  useEffect(() => {
    if (!open) return;
    let active = true;
    openerRef.current = document.activeElement as HTMLElement | null;
    if (mode === "detail" && assetId) {
      void client
        .getAsset(assetId)
        .then((res) => {
          if (active) applyDetailToForm(res);
        })
        .catch((err) => {
          if (active) setError(err instanceof Error ? err.message : "加载资产详情失败。");
        });
    }
    const timer = window.setTimeout(() => closeBtnRef.current?.focus(), 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
      const prev = openerRef.current;
      if (prev && prev.isConnected) prev.focus();
    };
  }, [open, mode, assetId, client, applyDetailToForm]);

  // 键盘 Esc 关闭抽屉
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const isCreate = mode === "create" && !activeId;
  const canEdit = isCreate || Boolean(detail?.canMaintain && detail.lifecycle === "active");

  async function handleNavigateRelation(targetAssetId: string) {
    if (activeId) {
      setNavStack((prev) => [...prev, activeId]);
    }
    setActiveId(targetAssetId);
    await loadAsset(targetAssetId);
  }

  async function handleBack() {
    const prevId = navStack.at(-1);
    if (!prevId) return;
    setNavStack((prev) => prev.slice(0, -1));
    setActiveId(prevId);
    await loadAsset(prevId);
  }

  async function handleSaveAndPublish() {
    setError("");
    setNotice("");
    let parsedDef: Record<string, unknown>;
    try {
      const raw = JSON.parse(definitionJson);
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        throw new Error("结构化定义必须是 JSON 对象。");
      }
      parsedDef = raw as Record<string, unknown>;
    } catch (err) {
      setError(err instanceof Error ? `结构化定义 JSON 格式有误：${err.message}` : "定义 JSON 格式有误。");
      return;
    }

    const trimmedName = name.trim();
    const trimmedCode = code.trim();
    if (!trimmedName || !trimmedCode) {
      setError("请填写资产代码与业务名称。");
      return;
    }

    const aliasList = aliasesText
      .split(/[、,，\n]/)
      .map((s) => s.trim())
      .filter(Boolean)
      .map((text) => ({ text, kind: "synonym" }));

    setSaving(true);
    try {
      const res = await client.saveAndPublishAsset({
        ...(detail ? { assetId: detail.assetId, expectedContentHash: detail.currentVersion.contentHash } : {}),
        kind,
        code: trimmedCode,
        domain: domain.trim() || "sales",
        ownerScopeId: ownerScopeId || undefined,
        usageScopeId: usageScopeId || undefined,
        name: trimmedName,
        summary: summary.trim(),
        unit: kind === "metric" ? unit.trim() || undefined : undefined,
        definition: parsedDef,
        aliases: aliasList,
        note: note.trim() || undefined,
      });
      setNotice(`已保存并立即生效（v${res.versionNo}）。`);
      onChanged();
      setActiveId(res.assetId);
      await loadAsset(res.assetId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败，请检查输入与权限后重试。");
    } finally {
      setSaving(false);
    }
  }

  async function handleArchive() {
    if (!detail) return;
    setArchiving(true);
    setError("");
    try {
      await client.archiveAsset(detail.assetId, detail.currentVersion.contentHash, archiveReason.trim() || "管理台归档");
      onChanged();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "归档失败（可能仍被其他已发布资产引用）。");
    } finally {
      setArchiving(false);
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
      <aside
        className="semantic-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={isCreate ? "新建语义资产" : `语义资产详情 · ${detail?.currentVersion.name ?? ""}`}
      >
        <header className="semantic-drawer-head">
          <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0 }}>
            {navStack.length > 0 && (
              <UiButton variant="quiet" onClick={() => void handleBack()} aria-label="返回上一项资产">
                <ArrowLeft size={16} aria-hidden="true" />
                返回
              </UiButton>
            )}
            <div style={{ minWidth: 0 }}>
              <strong style={{ display: "block", fontSize: "1.05rem" }}>
                {isCreate ? "新建语义资产" : detail?.currentVersion.name || "加载资产详情…"}
              </strong>
              {detail && (
                <span className="semantic-code">
                  {KIND_LABELS[detail.kind]} · {detail.code} · v{detail.currentVersion.versionNo} ·{" "}
                  {STATUS_LABELS[detail.currentVersion.status] ?? detail.currentVersion.status}
                </span>
              )}
            </div>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            className="icon-button"
            aria-label="关闭抽屉"
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </header>

        <div className="semantic-drawer-body">
          {loading && <p role="status">正在加载语义定义…</p>}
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

          {!loading && (
            <>
              <div className="semantic-form-grid">
                <div className="semantic-field">
                  <label htmlFor="sem-kind">资产类型</label>
                  <select
                    id="sem-kind"
                    value={kind}
                    disabled={!isCreate}
                    onChange={(e) => setKind(e.target.value as SemanticAssetKind)}
                  >
                    <option value="entity">业务实体（entity）</option>
                    <option value="term">共享术语（term）</option>
                    <option value="metric">业务指标（metric）</option>
                  </select>
                </div>

                <div className="semantic-field">
                  <label htmlFor="sem-domain">业务域</label>
                  <input
                    id="sem-domain"
                    value={domain}
                    disabled={!canEdit}
                    onChange={(e) => setDomain(e.target.value)}
                    placeholder="如 sales / finance / marketing / inventory"
                  />
                </div>

                <div className="semantic-field">
                  <label htmlFor="sem-code">唯一代码（code）</label>
                  <input
                    id="sem-code"
                    className="semantic-mono"
                    value={code}
                    disabled={!isCreate}
                    onChange={(e) => setCode(e.target.value)}
                    placeholder="如 sales.paid_gmv"
                  />
                </div>

                <div className="semantic-field">
                  <label htmlFor="sem-name">业务名称</label>
                  <input
                    id="sem-name"
                    value={name}
                    disabled={!canEdit}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="如 支付 GMV"
                  />
                </div>

                {kind === "metric" && (
                  <div className="semantic-field">
                    <label htmlFor="sem-unit">计量单位</label>
                    <input
                      id="sem-unit"
                      className="semantic-mono"
                      value={unit}
                      disabled={!canEdit}
                      onChange={(e) => setUnit(e.target.value)}
                      placeholder="cny_cent / count / ratio / qty"
                    />
                  </div>
                )}

                <div className="semantic-field">
                  <label htmlFor="sem-owner-scope">维护归属范围</label>
                  <select
                    id="sem-owner-scope"
                    value={ownerScopeId}
                    disabled={!isCreate}
                    onChange={(e) => setOwnerScopeId(e.target.value)}
                  >
                    {scopes
                      .filter((s) => isCreate ? s.canMaintain : true)
                      .map((s) => (
                        <option key={s.scopeId} value={s.scopeId}>
                          {s.displayName}（{s.kind}）
                        </option>
                      ))}
                  </select>
                </div>

                <div className="semantic-field">
                  <label htmlFor="sem-usage-scope">默认使用可见范围</label>
                  <select
                    id="sem-usage-scope"
                    value={usageScopeId}
                    disabled={!canEdit}
                    onChange={(e) => setUsageScopeId(e.target.value)}
                  >
                    {scopes.map((s) => (
                      <option key={s.scopeId} value={s.scopeId}>
                        {s.displayName}（{s.kind}）
                      </option>
                    ))}
                  </select>
                </div>

                <div className="semantic-field semantic-field-full">
                  <label htmlFor="sem-summary">口径说明</label>
                  <textarea
                    id="sem-summary"
                    value={summary}
                    disabled={!canEdit}
                    onChange={(e) => setSummary(e.target.value)}
                    placeholder="简明阐述业务含义、统计边界与典型适用场景"
                  />
                </div>

                <div className="semantic-field semantic-field-full">
                  <label htmlFor="sem-aliases">别名（顿号或逗号分隔）</label>
                  <input
                    id="sem-aliases"
                    value={aliasesText}
                    disabled={!canEdit}
                    onChange={(e) => setAliasesText(e.target.value)}
                    placeholder="例如：成交额、实付销售额"
                  />
                </div>

                <div className="semantic-field semantic-field-full">
                  <label htmlFor="sem-definition">结构化口径定义（JSON）</label>
                  <textarea
                    id="sem-definition"
                    className="semantic-mono"
                    rows={7}
                    value={definitionJson}
                    disabled={!canEdit}
                    onChange={(e) => setDefinitionJson(e.target.value)}
                  />
                </div>

                {canEdit && (
                  <div className="semantic-field semantic-field-full">
                    <label htmlFor="sem-note">变更备注（可选）</label>
                    <input
                      id="sem-note"
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder="记录本次修订原因，将写入发布审计流水"
                    />
                  </div>
                )}
              </div>

              {/* 可点击的关联实体/术语/指标跳转区 */}
              {detail &&
                (detail.relations.outbound.length > 0 || detail.relations.inbound.length > 0) && (
                  <section aria-label="关联语义资产">
                    <h3 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>关联定义（点击跳转查看）</h3>
                    {detail.relations.outbound.length > 0 && (
                      <div style={{ marginBottom: "10px" }}>
                        <small style={{ color: "var(--muted)", display: "block", marginBottom: "6px" }}>
                          指向 / 依赖的资产
                        </small>
                        <div className="semantic-link-chips">
                          {detail.relations.outbound.map((rel) => (
                            <button
                              key={rel.relationId}
                              type="button"
                              className="semantic-link-chip"
                              onClick={() => void handleNavigateRelation(rel.assetId)}
                            >
                              <Link2 size={14} aria-hidden="true" />
                              <span>{rel.name}</span>
                              <small>({KIND_LABELS[rel.kind]} · {rel.role})</small>
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                    {detail.relations.inbound.length > 0 && (
                      <div>
                        <small style={{ color: "var(--muted)", display: "block", marginBottom: "6px" }}>
                          被以下资产引用
                        </small>
                        <div className="semantic-link-chips">
                          {detail.relations.inbound.map((rel) => (
                            <button
                              key={rel.relationId}
                              type="button"
                              className="semantic-link-chip"
                              onClick={() => void handleNavigateRelation(rel.assetId)}
                            >
                              <Link2 size={14} aria-hidden="true" />
                              <span>{rel.name}</span>
                              <small>({KIND_LABELS[rel.kind]} · {rel.role})</small>
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                  </section>
                )}

              {/* 指标执行绑定摘要与治理入口 */}
              {detail && detail.kind === "metric" && (
                <section
                  aria-label="可执行绑定状态"
                  style={{
                    padding: "12px 14px",
                    borderRadius: "10px",
                    border: "1px solid var(--border)",
                    background: "var(--canvas)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                    <div>
                      <strong>当前工作区执行绑定（{detail.bindings.length}）</strong>
                      <p style={{ margin: "4px 0 0", fontSize: "0.85rem", color: "var(--muted)" }}>
                        保存定义仅立即生效于口径说明；正式取数执行绑定须经过试算与业务/数据双审批。
                      </p>
                    </div>
                    <UiButton variant="secondary" onClick={() => onOpenGovernance(detail)}>
                      管理绑定 / 试算与双审批
                    </UiButton>
                  </div>
                </section>
              )}

              {/* 归档二次确认面板 */}
              {detail && canEdit && confirmArchive && (
                <section
                  aria-label="确认归档"
                  style={{
                    padding: "12px 14px",
                    borderRadius: "10px",
                    border: "1px solid #e4a89e",
                    background: "var(--danger-soft)",
                  }}
                >
                  <strong style={{ color: "var(--danger)" }}>确认归档「{detail.currentVersion.name}」？</strong>
                  <p style={{ margin: "6px 0", fontSize: "0.875rem" }}>
                    系统将先检查是否仍有已发布资产引用此定义；无引用时归档并移出生效清单。
                  </p>
                  <div className="semantic-field" style={{ marginBottom: "10px" }}>
                    <label htmlFor="sem-archive-reason">归档原因</label>
                    <input
                      id="sem-archive-reason"
                      value={archiveReason}
                      onChange={(e) => setArchiveReason(e.target.value)}
                      placeholder="例如：已由新版指标替代"
                    />
                  </div>
                  <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                    <UiButton variant="secondary" onClick={() => setConfirmArchive(false)}>
                      取消
                    </UiButton>
                    <UiButton variant="danger" busy={archiving} onClick={() => void handleArchive()}>
                      确认归档
                    </UiButton>
                  </div>
                </section>
              )}
            </>
          )}
        </div>

        <footer className="semantic-drawer-foot">
          <div>
            {detail && canEdit && !confirmArchive && (
              <UiButton variant="danger" onClick={() => setConfirmArchive(true)}>
                <Trash2 size={15} aria-hidden="true" />
                归档移除
              </UiButton>
            )}
          </div>
          <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
            <UiButton variant="secondary" onClick={onClose}>
              关闭
            </UiButton>
            {canEdit && (
              <UiButton variant="primary" busy={saving} onClick={() => void handleSaveAndPublish()}>
                <Plus size={15} aria-hidden="true" />
                {isCreate ? "创建并立即生效" : "保存并立即生效"}
              </UiButton>
            )}
          </div>
        </footer>
      </aside>
    </div>
  );
}
