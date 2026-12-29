"use client";

import { useState, useEffect, useRef, type ReactNode } from "react";
import dynamic from "next/dynamic";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { AppLink } from "@/components/shell/app-link";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type { PagePayload } from "@/contracts/page";
import type { components } from "@/generated/api";
import "./style.css";

const Chart = dynamic(() => import("./charts"), { ssr: false });
type S = components["schemas"];
type Board = S["DashboardDetail"];
type Card = S["DashboardCard"];
type Scope = { tenantId: string; workspaceId: string };
type Kind = S["ReportItem"]["kind"];
const groups = {
  overview: "经营总览",
  channels: "渠道表现",
  inventory: "库存健康",
  custom: "专题看板",
};
const views = { reports: "分析报告", charts: "图表与视图", data: "数据结果" };
const denied = "当前账号未获得该卡片关联指标或数据连接的访问授权，数值已隐藏。";
const busyText = "正在核验权限并更新看板资产…";
const failed = "更新失败，请检查权限并重试。";
const format = (n: number) => n.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
function url(path: string, scope: Scope, params: Record<string, string> = {}) {
  return path + "?" + new URLSearchParams({ ...scope, ...params });
}
function root(path: string) {
  return path.split("?")[0].replace(/\/(analysis|boards|reports)(\/.*)?$/, "");
}
function useRead<T>(path?: string): { data?: T; error?: string } {
  const api = useDocumentSession();
  const [result, set] = useState<{ path: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!path) return;
    const ctl = new AbortController();
    api
      .request<T>(path, "GET", undefined, { signal: ctl.signal, retainOnNotFound: true })
      .then((data) => {
        if (!ctl.signal.aborted) set({ path, data });
      })
      .catch(() => {
        if (!ctl.signal.aborted) set({ path, error: "加载失败，请刷新重试。" });
      });
    return () => ctl.abort();
  }, [api, path]);
  return result && result.path === path ? result : {};
}
function Options() {
  return Object.entries(groups).map(([id, label]) => (
    <option key={id} value={id}>
      {label}
    </option>
  ));
}
function BoardModal({
  label,
  children,
  close,
}: {
  label: string;
  children: ReactNode;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    const trigger = document.activeElement;
    dialog.showModal();
    return () => {
      dialog.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className="da-modal da"
      aria-label={label}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <div className="da-head">
        <h2>{label}</h2>
        <button type="button" onClick={close}>
          关闭
        </button>
      </div>
      {children}
    </dialog>
  );
}

function CardView({ card, notes }: { card: Card; notes?: Board["callouts"] }) {
  const delta = card.delta === null ? null : card.delta * 100;
  const risk = delta !== null && delta !== 0 && delta > 0 === (card.polarity === "down_good");
  return (
    <section className={"da-card " + (card.type === "kpi_card" ? "da-kpi" : "")}>
      <h3>{card.title}</h3>
      {card.masked ? (
        <p>{denied}</p>
      ) : (
        <>
          {card.type === "kpi_card" ? (
            <>
              <strong>
                {card.value == null
                  ? "—"
                  : format(card.value * (card.format === "percent" ? 100 : 1))}{" "}
                <small>{card.unit}</small>
              </strong>
              {delta != null && (
                <span className={risk ? "da-risk" : "da-good"}>
                  {delta > 0 ? "↑ +" : delta < 0 ? "↓ " : "→ "}
                  {format(delta)}% {risk ? "风险" : delta === 0 ? "持平" : "改善"}
                </span>
              )}
            </>
          ) : card.type === "ranking_table" ? (
            <Results cards={[card]} />
          ) : (
            <Chart card={card} />
          )}
          {notes
            ?.filter((n) => n.card_id === card.id)
            .map((n, i) => (
              <p key={i} className="da-note">
                {n.text}
              </p>
            ))}
          <details>
            <summary>查看口径</summary>
            <small>
              {card.metric} · {card.unit} ·{" "}
              {card.polarity === "down_good" ? "越低越好" : "越高越好"}
              <br />
              来源 {card.dataset_id}
            </small>
          </details>
        </>
      )}
    </section>
  );
}

function Publication({ board, scope, close }: { board: Board; scope: Scope; close: () => void }) {
  const api = useDocumentSession(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  return (
    <BoardModal
      label="发布看板"
      close={() => {
        if (!busy) close();
      }}
    >
      <form
        className="da-settings"
        onSubmit={async (e) => {
          e.preventDefault();
          if (busy) return;
          const form = new FormData(e.currentTarget);
          setBusy(true);
          setError("");
          try {
            const updated = await api.request<Board>(url("dashboards/publish", scope), "POST", {
              draft_id: board.id,
              title: String(form.get("title")).trim(),
              category: form.get("group"),
              daily: form.has("daily"),
              save_report: form.has("report"),
            });
            close();
            api.navigate(root(location.pathname) + "/boards?boardId=" + updated.id);
          } catch {
            setError(failed);
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          看板名称
          <input name="title" maxLength={160} required defaultValue={board.title} />
        </label>
        <label>
          分组
          <select name="group" defaultValue={board.category}>
            <Options />
          </select>
        </label>
        <label>
          <input name="report" type="checkbox" defaultChecked /> 同步保存复盘报告
        </label>
        <label>
          <input type="checkbox" name="daily" /> 每日更新昨日数据 · 近 {board.days ?? 30} 天 ·
          仅刷新数据
        </label>
        {busy && <p role="status">{busyText}</p>}
        {error && <p role="alert">{error}</p>}
        <button className="da-primary" disabled={busy}>
          确认发布
        </button>
      </form>
    </BoardModal>
  );
}
export function Preview({ scope, run }: { scope: Scope; run: string }) {
  const api = useDocumentSession();
  const enabled = api.payload.session.capabilities.includes("module.boards");
  const { data } = useRead<S["DashboardDrafts"]>(
    enabled ? url("dashboards/drafts", scope, { run_id: run }) : undefined,
  );
  const draft = data?.items[0];
  const { data: loaded } = useRead<Board>(
    draft && !draft.cards ? url("dashboards/" + draft.id, scope) : undefined,
  );
  const board = loaded ?? draft;
  const [open, setOpen] = useState(false);
  if (!board?.cards || !data?.can_write || !board.can_write)
    return data?.evolution === "queued" ? (
      <p>已记录本次业务规范修订，后台正在执行安全进化门禁校验。</p>
    ) : null;
  return (
    <section className="da da-preview">
      <div className="da-head">
        <h2>{board.title}</h2>
        <b className="da-good">已核验</b>
      </div>
      <div className="da-grid">
        {board.cards
          .filter((c) => c.type === "kpi_card" || c.type === "dual_axis_combo")
          .slice(0, 5)
          .map((c) => (
            <CardView key={c.id} card={c} />
          ))}
      </div>
      <p>{board.excerpt}</p>
      <button className="da-primary" onClick={() => setOpen(true)}>
        发布看板
      </button>
      {open && <Publication scope={scope} board={board} close={() => setOpen(false)} />}
    </section>
  );
}

function choice(payload: PagePayload, items: S["DashboardItem"][]) {
  const params = new URL(payload.viewKey, "https://localhost").searchParams;
  const group = payload.page.id.split("-")[1];
  return (
    params.get("boardId") ?? items.find((item) => group === "all" || item.category === group)?.id
  );
}
export function BoardLinks({ payload }: { payload: PagePayload }) {
  const { tenantId, workspaceId } = payload.session.scope;
  const { data } = useRead<S["DashboardList"]>(
    tenantId && workspaceId ? url("dashboards", { tenantId, workspaceId }) : undefined,
  );
  const selected = choice(payload, data?.items ?? []);
  return (
    <nav aria-label="已发布看板" className="secondary-links">
      {data?.items.map((item) => (
        <AppLink
          key={item.id}
          className={"nav-item " + (item.id === selected ? "active" : "")}
          aria-current={item.id === selected ? "page" : undefined}
          href={root(payload.viewKey) + "/boards?boardId=" + item.id}
        >
          <span>{item.title}</span>
        </AppLink>
      ))}
    </nav>
  );
}

function Workspace({ initial, scope, base }: { initial: Board; scope: Scope; base: string }) {
  const api = useDocumentSession();
  const [board, setBoard] = useState(initial),
    [days, setDays] = useState(initial.days ?? 30),
    [filters, setFilters] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [dates, changeDates] = useState({ start: "", end: "" });
  const request = useRef(0);
  async function update(range: number, values: Record<string, string>, refresh = false) {
    const token = ++request.current;
    setError("");
    setBusy(refresh);
    try {
      const next = await api.request<Board>(
        url("dashboards/" + initial.id + (refresh ? "/refresh" : "/query"), scope),
        "POST",
        refresh
          ? {}
          : range === 0
            ? { days: 30, filters: values, ...dates }
            : { days: range, filters: values },
      );
      // 避免慢响应把后一次的权限遮蔽和筛选结果覆盖。
      if (token !== request.current) return;
      setBoard(next);
      if (refresh) {
        setDays(next.days ?? 30);
        setFilters({});
      }
    } catch {
      if (token === request.current) setError(failed);
    } finally {
      if (token === request.current) setBusy(false);
    }
  }
  const labels: Record<string, string> = { region: "区域", channel: "渠道", category: "商品类别" };
  return (
    <section className="da">
      <div className="da-head">
        <div>
          <small>
            {groups[board.category]} ·{" "}
            {new Date(board.refreshed_at ?? "").toLocaleDateString("zh-CN")}
          </small>
          <h1>{board.title}</h1>
        </div>
        <div className="da-actions">
          {board.can_write && (
            <button
              disabled={busy}
              className="da-primary"
              onClick={() => update(days, filters, true)}
            >
              刷新今日
            </button>
          )}
          {board.report_id && (
            <AppLink href={base + "/reports/reports?reportId=" + board.report_id}>查看报告</AppLink>
          )}
          <AppLink href={base + "/analysis?session=" + board.source_session_id}>
            返回分析会话
          </AppLink>
        </div>
      </div>
      <div className="da-actions">
        <label>
          时间范围
          <select
            disabled={busy}
            value={days}
            onChange={(e) => {
              const n = Number(e.target.value);
              setDays(n);
              if (n !== 0) void update(n, filters);
            }}
          >
            <option value="0">自定义日期</option>
            {Array.from(new Set([7, 30, 90, initial.days ?? 30])).map((n) => (
              <option key={n} value={n}>
                近 {n} 天
              </option>
            ))}
          </select>
        </label>
        {days === 0 && (
          <form
            className="da-actions"
            onSubmit={(e) => {
              e.preventDefault();
              void update(0, filters);
            }}
          >
            <label>
              开始日期
              <input
                type="date"
                required
                value={dates.start}
                max={dates.end || undefined}
                onChange={(e) => changeDates({ ...dates, start: e.target.value })}
              />
            </label>
            <label>
              结束日期
              <input
                type="date"
                required
                min={dates.start || undefined}
                value={dates.end}
                onChange={(e) => changeDates({ ...dates, end: e.target.value })}
              />
            </label>
            <button disabled={busy}>应用日期</button>
          </form>
        )}
        {Object.entries(board.filters).map(([field, options]) => (
          <label key={field}>
            {labels[field] ?? field}
            <select
              disabled={busy}
              value={filters[field] ?? ""}
              onChange={(e) => {
                const next = { ...filters };
                if (e.target.value) next[field] = e.target.value;
                else delete next[field];
                setFilters(next);
                if (days !== 0 || (dates.start && dates.end)) void update(days, next);
              }}
            >
              <option value="">全部</option>
              {options.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
        ))}
      </div>
      {busy && <p role="status">{busyText}</p>}
      {error && <p role="alert">{error}</p>}
      {board.warnings?.map((w) => (
        <p key={w}>{w}</p>
      ))}
      <div className="da-grid">
        {board.cards.map((c) => (
          <CardView key={c.id} card={c} notes={board.callouts} />
        ))}
      </div>
    </section>
  );
}

export function AssetPage({ payload, scope }: { payload: PagePayload; scope: Scope }) {
  const base = root(payload.viewKey);
  const report = payload.page.section === "reports";
  const { data, error } = useRead<S["DashboardList"]>(
    report ? undefined : url("dashboards", scope),
  );
  const key = choice(payload, data?.items ?? []);
  const result = useRead<Board>(!report && key ? url("dashboards/" + key, scope) : undefined);
  if (report) return <Archive payload={payload} scope={scope} base={base} />;
  if (error || result.error) return <p role="alert">{error || result.error}</p>;
  if (data && !key)
    return (
      <section className="da da-empty">
        <h2>当前工作区暂无已发布看板。</h2>
        {data.can_write && <AppLink href={base + "/analysis"}>前往分析空间生成看板</AppLink>}
      </section>
    );
  return result.data ? (
    <Workspace initial={result.data} scope={scope} base={base} />
  ) : (
    <p role="status">正在读取看板…</p>
  );
}

function rows(cards: Card[]) {
  return cards
    .filter((c) => !c.masked)
    .flatMap((c) =>
      (c.series.length ? c.series : [{ label: "合计", value: c.value, secondary: null }]).map(
        (point) => [
          c.title,
          point.label,
          String(point.value ?? ""),
          c.unit,
          String(point.secondary ?? ""),
        ],
      ),
    );
}
const header = ["指标", "分组", "结果", "单位", "对比值"];
function Results({ cards }: { cards: Card[] }) {
  return (
    <div className="da-table" tabIndex={0}>
      <table>
        <thead>
          <tr>
            {header.map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows(cards).map((row, i) => (
            <tr key={i}>
              {row.map((x, j) => (
                <td key={j}>{x}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
function download(cards: Card[]) {
  // 给电子表格可能解析为公式的文本加前缀，防止导出的维度值被执行。
  const csv = [header, ...rows(cards)]
    .map((row) =>
      row
        .map((field) => '"' + field.replace(/^[\s]*[=+@-]/, "'$&").replaceAll('"', '""') + '"')
        .join(","),
    )
    .join("\r\n");
  const file = URL.createObjectURL(new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.download = "dashboard.csv";
  link.href = file;
  link.click();
  setTimeout(() => URL.revokeObjectURL(file), 1000);
}

function Reading({
  scope,
  id,
  kind,
  base,
  close,
}: {
  scope: Scope;
  id: string;
  kind: Kind;
  base: string;
  close: () => void;
}) {
  const api = useDocumentSession();
  const path = url("reports/" + id, scope, { kind });
  const { data, error } = useRead<S["ReportDetail"]>(path);
  const [selected, setSelected] = useState<Card>();
  const [failedExport, fail] = useState(false);
  async function exportRows() {
    try {
      const current = await api.request<S["ReportDetail"]>(path);
      if (current.masked) {
        close();
        return;
      }
      download(current.cards);
    } catch {
      fail(true);
    }
  }
  return (
    <BoardModal label={data?.title ?? views[kind]} close={close}>
      {error && <p role="alert">{error}</p>}
      {data &&
        (data.masked ? (
          <p>{denied}</p>
        ) : (
          <>
            {kind === "reports" && (
              <article className="da-reading">
                <small>
                  已核验 · 归档于 {new Date(data.published_at).toLocaleDateString("zh-CN")}
                </small>
                <Markdown
                  remarkPlugins={[remarkGfm]}
                  skipHtml
                  disallowedElements={["img"]}
                  components={{
                    a: ({ href, children }) => {
                      const ref = data.cards.find((c) => "#card-" + c.id === href && !c.masked);
                      return ref ? (
                        <button onClick={() => setSelected(ref)}>{children}</button>
                      ) : (
                        <span>{children}</span>
                      );
                    },
                  }}
                >
                  {data.markdown_body.replace(/\[\[([\w-]+):([+\-\d.eE%]+)\]\]/g, "[$2](#card-$1)")}
                </Markdown>
                {selected && <CardView card={selected} />}
              </article>
            )}
            {kind === "charts" && (
              <div className="da-grid">
                {data.cards.map((c) => (
                  <CardView card={c} key={c.id} />
                ))}
              </div>
            )}
            {kind === "data" && (
              <>
                <Results cards={data.cards} />
                <button onClick={exportRows}>导出 CSV</button>
                {failedExport && <p role="alert">导出失败，请重试。</p>}
              </>
            )}
            <div className="da-actions">
              <AppLink href={base + "/boards?boardId=" + data.dashboard_id}>查看看板</AppLink>
              <AppLink href={base + "/analysis?session=" + data.source_session_id}>
                返回分析会话
              </AppLink>
            </div>
          </>
        ))}
    </BoardModal>
  );
}
function Archive({ payload, scope, base }: { payload: PagePayload; scope: Scope; base: string }) {
  const kind = payload.page.path.split("/")[1] ?? "all";
  const [page, setPage] = useState(1),
    [q, setQ] = useState(""),
    [category, group] = useState("");
  const params = { kind, page: String(page), q, ...(category ? { category } : {}) };
  const { data, error } = useRead<S["ReportList"]>(url("reports", scope, params));
  const linked = new URL(payload.viewKey, "https://localhost").searchParams.get("reportId");
  const [active, open] = useState<{ id: string; kind: Kind } | null>(
    linked ? { id: linked, kind: "reports" } : null,
  );
  return (
    <section className="da">
      <h1>{payload.page.title}</h1>
      <form
        className="da-actions"
        onSubmit={(e) => {
          e.preventDefault();
          setPage(1);
          setQ(String(new FormData(e.currentTarget).get("search") ?? "").trim());
        }}
      >
        <input
          aria-label="检索归档"
          name="search"
          type="search"
          maxLength={160}
          placeholder="搜索标题或报告摘要"
        />
        <label>
          主题
          <select
            value={category}
            onChange={(e) => {
              group(e.target.value);
              setPage(1);
            }}
          >
            <option value="">全部</option>
            <Options />
          </select>
        </label>
        <button className="da-primary">检索</button>
      </form>
      {error ? (
        <p role="alert">{error}</p>
      ) : !data ? (
        <p role="status">正在读取归档…</p>
      ) : !data.total ? (
        <p className="da-empty">当前分类下暂无已归档的分析报告或图表视图。</p>
      ) : (
        <>
          <div className="da-list">
            {data.items.map((r) => (
              <button key={r.kind + r.id} onClick={() => open(r)}>
                <small>
                  {views[r.kind]} · {groups[r.category]} ·{" "}
                  {new Date(r.published_at).toLocaleDateString("zh-CN")}
                </small>
                <strong>{r.title}</strong>
                {r.excerpt && <span>{r.excerpt}</span>}
              </button>
            ))}
          </div>
          {data.total > 20 && (
            <div className="da-actions">
              <button disabled={page === 1} onClick={() => setPage(page - 1)}>
                上一页
              </button>
              第 {page} 页
              <button disabled={page * 20 >= data.total} onClick={() => setPage(page + 1)}>
                下一页
              </button>
            </div>
          )}
        </>
      )}
      {active && <Reading {...active} base={base} scope={scope} close={() => open(null)} />}
    </section>
  );
}
