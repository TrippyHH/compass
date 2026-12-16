"use client";
/**
 * 「数据与语义 → 指标口径」管理控制台（/admin/data/metrics）。
 *
 * 布局与交互约定（TECH_DESIGN §3.2 & docs/ui-style-guide.md）：
 * - 支持按类型（实体/术语/指标）、业务域、维护归属及状态筛选；
 * - 顶部操作栏并列呈现「新建资产」、「资产授权」、「来源与发布」；
 * - 点击目录行在右侧滑出详情与编辑抽屉，支持沿关系跳转查看相邻定义。
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CircleAlert,
  GitBranch,
  Plus,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import type { PagePayload } from "@/contracts/page";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { UiButton } from "@/components/ui/button";
import {
  createSemanticClient,
  type SemanticAssetDetail,
  type SemanticAssetKind,
  type SemanticCatalogItem,
  type SemanticScopeItem,
} from "./client";
import { SemanticAssetDrawer } from "./drawer";
import { SemanticAssetGrantsDrawer } from "./asset-grants-drawer";
import { SemanticGovernanceDrawer } from "./governance-drawer";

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

export function SemanticGovernancePage({ payload }: { payload: PagePayload }) {
  const api = useDocumentSession();
  const { tenantId, workspaceId } = payload.session.scope;
  const capabilities = payload.session.capabilities;

  const canRead =
    capabilities.includes("semantics.read") ||
    capabilities.includes("semantics.manage") ||
    capabilities.includes("module.admin.data");
  const canManage =
    capabilities.includes("semantics.manage") || capabilities.includes("semantics.draft");
  const canGrantAssets = capabilities.includes("semantics.manage");

  const client = useMemo(
    () => (tenantId && workspaceId ? createSemanticClient(api, { tenantId, workspaceId }) : null),
    [api, tenantId, workspaceId],
  );

  // 筛选条件
  const [kindFilter, setKindFilter] = useState<string>("all");
  const [domainFilter, setDomainFilter] = useState<string>("");
  const [ownerScopeFilter, setOwnerScopeFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [searchText, setSearchText] = useState<string>("");

  // 列表与范围数据
  const [items, setItems] = useState<SemanticCatalogItem[]>([]);
  const [scopes, setScopes] = useState<SemanticScopeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // 三类右侧抽屉状态
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerMode, setDrawerMode] = useState<"create" | "detail">("detail");
  const [selectedAssetId, setSelectedAssetId] = useState<string | null>(null);
  const [grantsOpen, setGrantsOpen] = useState(false);
  const [govOpen, setGovOpen] = useState(false);
  const [govTab, setGovTab] = useState<"binding" | "sources" | "releases">("releases");
  const [govAsset, setGovAsset] = useState<SemanticAssetDetail | null>(null);

  const loadData = useCallback(async () => {
    if (!client) return;
    setLoading(true);
    setError("");
    try {
      const [assetsRes, scopesRes] = await Promise.all([
        client.listAssets({
          kind: kindFilter !== "all" ? kindFilter : undefined,
          domain: domainFilter || undefined,
          ownerScopeId: ownerScopeFilter || undefined,
          status: statusFilter !== "all" ? statusFilter : undefined,
          q: searchText.trim() || undefined,
        }),
        client.listScopes(),
      ]);
      setItems(assetsRes.items);
      setScopes(scopesRes.scopes);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载语义目录失败，请稍后重试。");
    } finally {
      setLoading(false);
    }
  }, [client, kindFilter, domainFilter, ownerScopeFilter, statusFilter, searchText]);

  useEffect(() => {
    if (!canRead || !client) return;
    let active = true;
    void Promise.all([
      client.listAssets({
        kind: kindFilter !== "all" ? kindFilter : undefined,
        domain: domainFilter || undefined,
        ownerScopeId: ownerScopeFilter || undefined,
        status: statusFilter !== "all" ? statusFilter : undefined,
        q: searchText.trim() || undefined,
      }),
      client.listScopes(),
    ])
      .then(([assetsRes, scopesRes]) => {
        if (!active) return;
        setItems(assetsRes.items);
        setScopes(scopesRes.scopes);
        setError("");
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "加载语义目录失败，请稍后重试。");
      });
    return () => {
      active = false;
    };
  }, [canRead, client, kindFilter, domainFilter, ownerScopeFilter, statusFilter, searchText]);

  const domains = useMemo(() => {
    const set = new Set<string>(["sales", "finance", "marketing", "inventory"]);
    for (const item of items) {
      if (item.domain) set.add(item.domain);
    }
    return [...set].sort();
  }, [items]);

  if (!tenantId || !workspaceId || !client) {
    return (
      <section className="ui-panel" aria-label="指标口径">
        <p className="ui-notice" data-tone="warning">
          <CircleAlert size={17} aria-hidden="true" /> 请先选择具体的租户与工作空间以管理语义资产。
        </p>
      </section>
    );
  }

  if (!canRead) {
    return (
      <section className="ui-panel" aria-label="指标口径">
        <p className="ui-notice" data-tone="warning">
          <CircleAlert size={17} aria-hidden="true" /> 当前账户尚未获得语义目录查看权限，请联系管理员开通
          <code>semantics.read</code> 权限。
        </p>
      </section>
    );
  }

  return (
    <section className="semantic-page" aria-label="企业经营语义治理">
      <header className="semantic-header">
        <div className="semantic-header-title">
          <h1>指标口径与语义目录</h1>
          <p>
            统一维护业务实体、共享术语与正式指标口径；支持按部门/成员批量授权、受管试算、双审批与灰度发布。
          </p>
        </div>
        <div className="semantic-header-actions">
          {canManage && (
            <UiButton
              variant="primary"
              onClick={() => {
                setDrawerMode("create");
                setSelectedAssetId(null);
                setDrawerOpen(true);
              }}
            >
              <Plus size={16} aria-hidden="true" />
              新建资产
            </UiButton>
          )}
          {canGrantAssets && (
            <UiButton variant="secondary" onClick={() => setGrantsOpen(true)}>
              <ShieldCheck size={16} aria-hidden="true" />
              资产授权
            </UiButton>
          )}
          <UiButton
            variant="secondary"
            onClick={() => {
              setGovAsset(null);
              setGovTab("releases");
              setGovOpen(true);
            }}
          >
            <GitBranch size={16} aria-hidden="true" />
            来源与发布
          </UiButton>
          <UiButton variant="quiet" busy={loading} onClick={() => void loadData()} aria-label="刷新语义目录">
            <RefreshCw size={16} aria-hidden="true" />
            刷新
          </UiButton>
        </div>
      </header>

      {/* 多维筛选条 */}
      <div className="semantic-filters" role="search" aria-label="筛选语义资产">
        <div className="semantic-filter-tabs" role="group" aria-label="资产类型筛选">
          {[
            ["all", "全部"],
            ["metric", "指标"],
            ["term", "术语"],
            ["entity", "实体"],
          ].map(([val, label]) => (
            <button
              key={val}
              type="button"
              className="semantic-tab"
              aria-pressed={kindFilter === val}
              onClick={() => setKindFilter(val)}
            >
              {label}
            </button>
          ))}
        </div>

        <select
          className="semantic-filter-select"
          aria-label="按业务域筛选"
          value={domainFilter}
          onChange={(e) => setDomainFilter(e.target.value)}
        >
          <option value="">全部业务域</option>
          {domains.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>

        <select
          className="semantic-filter-select"
          aria-label="按维护归属筛选"
          value={ownerScopeFilter}
          onChange={(e) => setOwnerScopeFilter(e.target.value)}
        >
          <option value="">全部维护归属</option>
          {scopes.map((s) => (
            <option key={s.scopeId} value={s.scopeId}>
              {s.displayName}
            </option>
          ))}
        </select>

        <select
          className="semantic-filter-select"
          aria-label="按状态筛选"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
        >
          <option value="all">全部状态</option>
          <option value="published">已发布</option>
          <option value="draft">草稿</option>
          <option value="pending_business">待业务审批</option>
          <option value="pending_data">待数据审批</option>
          <option value="approved">待发布</option>
          <option value="returned">已退回</option>
          <option value="archived">已归档</option>
        </select>

        <input
          className="semantic-filter-input"
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
          placeholder="搜索名称、代码、别名或口径摘要…"
          aria-label="搜索语义资产"
        />
      </div>

      {error && (
        <p className="ui-notice" data-tone="danger" role="alert">
          <CircleAlert size={16} aria-hidden="true" /> {error}
        </p>
      )}

      {/* 主目录表格（水平溢出时局部滚动） */}
      <div className="semantic-table-wrap">
        <table className="semantic-table">
          <thead>
            <tr>
              <th>资产名称与代码</th>
              <th>类型</th>
              <th>业务域</th>
              <th>维护归属 / 可见范围</th>
              <th>版本与状态</th>
              <th>正式取数</th>
              <th>口径说明</th>
            </tr>
          </thead>
          <tbody>
            {!loading && items.length === 0 && (
              <tr>
                <td colSpan={7} style={{ textAlign: "center", padding: "32px", color: "var(--muted)" }}>
                  当前筛选条件下暂无语义资产。{canManage ? "可点击右上角「新建资产」创建定义。" : ""}
                </td>
              </tr>
            )}
            {items.map((item) => (
              <tr
                key={item.assetId}
                onClick={() => {
                  setDrawerMode("detail");
                  setSelectedAssetId(item.assetId);
                  setDrawerOpen(true);
                }}
              >
                <td>
                  <button
                    type="button"
                    className="semantic-name-btn"
                    onClick={(e) => {
                      e.stopPropagation();
                      setDrawerMode("detail");
                      setSelectedAssetId(item.assetId);
                      setDrawerOpen(true);
                    }}
                  >
                    {item.name}
                  </button>
                  <span className="semantic-code">{item.code}</span>
                </td>
                <td>
                  <span className="semantic-badge">{KIND_LABELS[item.kind]}</span>
                </td>
                <td>{item.domain}</td>
                <td>
                  <div>{item.ownerScopeName}</div>
                  <span className="semantic-code">可见：{item.usageScopeName}</span>
                </td>
                <td>
                  <span
                    className="semantic-badge"
                    data-tone={
                      item.lifecycle === "archived"
                        ? "danger"
                        : item.status === "published"
                          ? "primary"
                          : "warning"
                    }
                  >
                    v{item.versionNo} ·{" "}
                    {item.lifecycle === "archived"
                      ? "已归档"
                      : STATUS_LABELS[item.status] ?? item.status}
                  </span>
                </td>
                <td>
                  {item.kind !== "metric" ? (
                    <span style={{ color: "var(--muted)" }}>—</span>
                  ) : item.hasPublishedBinding ? (
                    <span className="semantic-badge" data-tone="primary">
                      可执行
                    </span>
                  ) : item.candidateBindingCount > 0 ? (
                    <span className="semantic-badge" data-tone="warning">
                      待核准（{item.candidateBindingCount}）
                    </span>
                  ) : (
                    <span className="semantic-badge">仅定义</span>
                  )}
                </td>
                <td className="semantic-summary-cell">{item.summary || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* 右侧抽屉：详情 / 新建 / 编辑（按 open 条件挂载以自然重置内部表单状态） */}
      {drawerOpen && (
        <SemanticAssetDrawer
          key={`${drawerMode}:${selectedAssetId ?? "new"}`}
          open={drawerOpen}
          mode={drawerMode}
          assetId={selectedAssetId}
          client={client}
          scopes={scopes}
          onClose={() => setDrawerOpen(false)}
          onChanged={() => void loadData()}
          onOpenGovernance={(detail) => {
            setGovAsset(detail);
            setGovTab("binding");
            setGovOpen(true);
          }}
        />
      )}

      {/* 右侧抽屉：组织资产使用授权 */}
      {grantsOpen && (
        <SemanticAssetGrantsDrawer
          open={grantsOpen}
          client={client}
          onClose={() => setGrantsOpen(false)}
          onUpdated={() => void loadData()}
        />
      )}

      {/* 右侧抽屉：执行绑定试算、双审批、来源登记与分区回滚 */}
      {govOpen && (
        <SemanticGovernanceDrawer
          key={`${govTab}:${govAsset?.assetId ?? "global"}`}
          open={govOpen}
          initialTab={govTab}
          asset={govAsset}
          workspaceId={workspaceId}
          client={client}
          onClose={() => setGovOpen(false)}
          onChanged={() => void loadData()}
        />
      )}
    </section>
  );
}
