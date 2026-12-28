"use client";
import { useState, useEffect, useRef, useCallback } from "react";
import { Boxes, Plug, Search, Plus, RotateCw, Cloud, Building2, ArrowUpRight } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { ApiError } from "@/client/request-scope";
import type { components } from "@/generated/api";
import { Drawer, type Panel, Report, Mode } from "./drawer";
import "./plugins.css";

type S = components["schemas"];
export type Item = S["PluginItem"];
export type Connection = S["PluginConnection"];
export type Check = S["PluginReport"];
export type Submit = (path: string, method: string, body: object) => Promise<void>;
const states = { published: "已上架", draft: "草稿", pending_review: "待审核", disabled: "已下架" };
const tabs = ["插件市场", "我的插件", "上架审核"];
const errorText = (e: unknown) =>
  e instanceof ApiError && e.status === 409
    ? "插件状态已被更新，请刷新最新列表后重试。"
    : e instanceof Error
      ? e.message
      : "操作失败，请重试。";
export function PluginsPage({
  scope,
  platform,
  admin,
}: {
  scope: { tenantId: string; workspaceId: string };
  platform: boolean;
  admin: boolean;
}) {
  const api = useDocumentSession();
  const params = new URLSearchParams(scope).toString();
  const [market, setMarket] = useState<Item[]>([]);
  const [mine, setMine] = useState<S["PluginConnections"]>();
  const [catalog, setCatalog] = useState<Item[]>([]);
  const [tab, setTab] = useState(0);
  const [panel, setPanel] = useState<Panel>();
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Check>();
  const sequence = useRef(0);
  const load = useCallback(
    async (signal?: AbortSignal) => {
      const id = ++sequence.current;
      const get = <T,>(path: string, review = "") =>
        api.request<T>("plugins/" + path + "?" + params + review, "GET", undefined, { signal });
      try {
        const [items, connections, entries, publicList] = await Promise.all([
          get<S["PluginList"]>("marketplace"),
          get<S["PluginConnections"]>("connections"),
          get<S["PluginList"]>("catalog", admin ? "&review=tenant" : ""),
          platform ? get<S["PluginList"]>("catalog", "&review=public") : undefined,
        ]);
        if (sequence.current !== id) return;
        setMarket(items.items);
        setMine(connections);
        setCatalog(
          Array.from(
            new Map(
              [...entries.items, ...(publicList?.items ?? [])].map((i) => [i.id, i]),
            ).values(),
          ),
        );
        setError("");
      } catch {
        if (!signal?.aborted && sequence.current === id)
          setError("插件列表暂时无法加载，请稍后重试。");
      }
    },
    [api, params, admin, platform],
  );
  useEffect(() => {
    // 切换工作区时取消旧请求，防止延迟响应覆盖新范围。
    const controller = new AbortController();
    void Promise.resolve().then(() => {
      if (!controller.signal.aborted) return load(controller.signal);
    });
    return () => controller.abort();
  }, [load]);
  function open(next: Panel) {
    setPanel(next);
    setReport(undefined);
    setError("");
    setNotice("");
  }
  function change(i: number) {
    setTab(i);
    setSearch("");
    setFilter("");
    setReport(undefined);
    setNotice("");
  }
  const submit: Submit = async (path, method, body) => {
    if (busy) return;
    setBusy(true);
    setError("");
    setReport(undefined);
    setNotice("");
    try {
      const review =
        panel?.item?.visibility === "platform_public" && /\/(review|disable)$/.test(path)
          ? "&review=public"
          : "";
      const result = await api.request<Check | Item | Connection | undefined>(
        "plugins/" + path + "?" + params + review,
        method,
        body,
        { retainOnNotFound: true },
      );
      if (result && "passed" in result) {
        setReport(result);
        if ("connectionId" in body) await load();
        return;
      }
      setPanel(undefined);
      if (result && "lastCheck" in result && result.lastCheck) setReport(result.lastCheck);
      if (path === "connections") setTab(1);
      if (path === "catalog" || path.endsWith("/check") || path.endsWith("/submit")) setTab(1);
      setNotice(method === "DELETE" ? "连接已删除。" : "已保存更改。");
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const shown = market.filter(
    (i) =>
      (!filter || i.source === filter) &&
      [i.name, i.slug, i.summary, ...i.discoveredTools.map((t) => t.name)]
        .join(" ")
        .toLowerCase()
        .includes(search.trim().toLowerCase()),
  );
  const personal = mine?.items ?? [];
  const entries = catalog.filter((i) =>
    tab === 2
      ? i.canReview && i.status !== "draft"
      : i.canEdit || (!i.canReview && i.source === "submitted"),
  );
  const names = tabs.slice(0, admin ? 3 : 2);
  const catalogList = (
    <div className="pm-grid">
      {entries.map((i) => (
        <article key={i.id}>
          <span className="pm-chip">{states[i.status]}</span>
          <h3>{i.name}</h3>
          <p>{i.summary}</p>
          <small>
            {i.visibility === "platform_public" ? "平台公共" : "租户私有"} · {i.authType} · v
            {i.revision}
          </small>
          {i.reviewComment && <p>审核意见 · {i.reviewComment}</p>}
          <div className="pm-actions">
            <button onClick={() => open({ kind: "preview", item: i })}>查看工具</button>
            {i.canEdit && (
              <>
                <button onClick={() => open({ kind: "draft", item: i })}>编辑草稿</button>
                <button onClick={() => open({ kind: "check", item: i })}>运行准入质检</button>
                <button
                  disabled={!i.lastCheck?.passed || busy}
                  onClick={() =>
                    submit("catalog/" + i.id + "/submit", "POST", { revision: i.revision })
                  }
                >
                  提交审核
                </button>
              </>
            )}
            {tab === 2 &&
              i.canReview &&
              (i.status === "pending_review"
                ? ["approve", "reject"]
                : i.status === "published"
                  ? ["disable"]
                  : ["restore"]
              ).map((action) => (
                <button key={action} onClick={() => open({ kind: "review", item: i, action })}>
                  {action === "approve"
                    ? "批准"
                    : action === "reject"
                      ? "驳回"
                      : action === "disable"
                        ? "一键下架"
                        : "恢复上架"}
                </button>
              ))}
          </div>
        </article>
      ))}
    </div>
  );
  return (
    <section className="pm" aria-label="插件管理">
      <header>
        <div>
          <p>管理工作区内的 MCP 工具和个人接入凭据。</p>
        </div>
        <div className="pm-actions">
          <button onClick={() => open({ kind: "draft" })}>
            <ArrowUpRight size={16} />
            提交插件上架
          </button>
          <button className="pm-primary" onClick={() => open({ kind: "connection" })}>
            <Plus size={17} />
            自定义 MCP 接入
          </button>
        </div>
      </header>
      <div className="pm-tabs" role="tablist" aria-label="插件视图">
        {names.map((name, i) => (
          <button
            key={name}
            role="tab"
            aria-selected={tab === i}
            aria-controls="plugin-panel"
            id={"plugin-tab-" + i}
            tabIndex={tab === i ? 0 : -1}
            onClick={() => change(i)}
            onKeyDown={(e) => {
              if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
              e.preventDefault();
              const next =
                e.key === "Home"
                  ? 0
                  : e.key === "End"
                    ? names.length - 1
                    : (i + (e.key === "ArrowRight" ? 1 : -1) + names.length) % names.length;
              change(next);
              document.getElementById("plugin-tab-" + next)?.focus();
            }}
          >
            {name}
          </button>
        ))}
      </div>
      {!panel && (
        <>
          <div role="status">
            {notice}
            {report && <Report check={report} />}
          </div>
          {error && (
            <div role="alert">
              {error}
              <button onClick={() => load()}>
                <RotateCw size={14} />
                刷新
              </button>
            </div>
          )}
        </>
      )}
      <div id="plugin-panel" role="tabpanel" aria-labelledby={"plugin-tab-" + tab}>
        {!mine && !error && <p>正在加载插件列表…</p>}
        {mine && tab === 0 && (
          <>
            <div className="pm-filters">
              <label>
                <Search size={16} />
                <input
                  aria-label="搜索插件"
                  placeholder="搜索插件或工具"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </label>
              <select
                aria-label="插件来源"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              >
                <option value="">全部来源</option>
                <option value="builtin_preset">内置预置</option>
                <option value="submitted">成员提交</option>
              </select>
            </div>
            {!shown.length && (
              <p className="pm-empty">
                {market.length
                  ? "未找到匹配的插件。"
                  : "暂无已上架的插件。你可以点击「自定义 MCP 接入」直接连接 Streamable HTTP MCP 服务。"}
              </p>
            )}
            <div className="pm-grid">
              {shown.map((i) => {
                const c = personal.find((v) => v.id === i.connectionId || v.catalogItemId === i.id);
                return (
                  <article key={i.id}>
                    <div className="pm-actions">
                      <span className="pm-icon">
                        {i.visibility === "platform_public" ? <Cloud /> : <Building2 />}
                      </span>
                      <span className="pm-chip">
                        {i.source === "builtin_preset" ? "内置预置" : "成员提交"}
                      </span>
                      {c && <span className="pm-chip">已接入</span>}
                    </div>
                    <h3>{i.name}</h3>
                    <p>{i.summary}</p>
                    <small>
                      {i.visibility === "platform_public" ? "平台公共" : "租户私有"} ·{" "}
                      {i.authType === "none" ? "免认证" : "Bearer"} · {i.discoveredTools.length}{" "}
                      个工具
                    </small>
                    <div className="pm-actions">
                      <button onClick={() => open({ kind: "preview", item: i })}>
                        <Boxes size={15} />
                        查看工具
                      </button>
                      <button onClick={() => open({ kind: "connection", item: i, connection: c })}>
                        <Plug size={15} />
                        {c ? "管理接入" : "接入"}
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          </>
        )}
        {mine && tab === 1 && (
          <>
            <div className="pm-load">
              <strong>Tool Search</strong>
              <p>
                当前已开启 {mine.enabledCount} 个插件（共 {mine.toolCount} 个外部工具），默认启用
                Tool Search 按需动态发现，预计节省约 {mine.savedPct}% 初始工具声明 Token。
              </p>
              <progress aria-label="初始声明节省率" value={mine.savedPct} max="100" />
              <button onClick={() => open({ kind: "trial" })}>检索试测</button>
            </div>
            {!personal.length ? (
              <p className="pm-empty">
                你尚未接入任何插件。前往「插件市场」一键接入内置插件，或添加自定义 MCP。
              </p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>连接</th>
                    <th>启用</th>
                    <th>加载模式</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {personal.map((c) => {
                    const patch = (data: object) =>
                      submit("connections/" + c.id, "PATCH", { revision: c.revision, ...data });
                    return (
                      <tr key={c.id}>
                        <td>
                          <strong>{c.name}</strong>
                          <p>
                            {!c.available
                              ? "已下架"
                              : c.checkStatus === "passed"
                                ? "质检通过"
                                : c.checkStatus === "failed"
                                  ? "质检失败"
                                  : "待质检"}{" "}
                            · {c.lastCheck?.tools?.length ?? 0} 个工具
                          </p>
                          {c.lastSyncWarning && <small>{c.lastSyncWarning}</small>}
                        </td>
                        <td>
                          <input
                            type="checkbox"
                            role="switch"
                            aria-label={"启用 " + c.name}
                            checked={c.enabled && c.available}
                            disabled={busy || !c.available || c.checkStatus !== "passed"}
                            onChange={(e) => patch({ enabled: e.target.checked })}
                          />
                        </td>
                        <td>
                          <Mode
                            mode={c.loadingMode}
                            disabled={busy || !c.available}
                            onChange={(loadingMode) => patch({ loadingMode })}
                          />
                        </td>
                        <td>
                          <div className="pm-actions">
                            <button
                              disabled={busy || !c.available}
                              onClick={() =>
                                submit("connections/probe", "POST", { connectionId: c.id })
                              }
                            >
                              测试
                            </button>
                            <button
                              disabled={!c.available}
                              onClick={() => open({ kind: "connection", connection: c })}
                            >
                              编辑
                            </button>
                            {c.source === "custom" && c.checkStatus === "passed" && (
                              <button onClick={() => open({ kind: "draft", connection: c })}>
                                提交上架
                              </button>
                            )}
                            <button onClick={() => open({ kind: "delete", connection: c })}>
                              删除
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            <h2>我的上架申请</h2>
            {entries.length ? catalogList : <p>暂无申请。</p>}
          </>
        )}
        {mine &&
          tab === 2 &&
          (entries.length ? catalogList : <p className="pm-empty">当前没有待审核的插件条目。</p>)}
      </div>
      {panel && (
        <Drawer
          panel={
            panel.connection
              ? {
                  ...panel,
                  connection:
                    personal.find((c) => c.id === panel.connection?.id) ?? panel.connection,
                }
              : panel
          }
          connections={personal}
          close={() => {
            setPanel(undefined);
            setReport(undefined);
            setError("");
          }}
          submit={submit}
          busy={busy}
          error={error}
          report={report}
        />
      )}
    </section>
  );
}
