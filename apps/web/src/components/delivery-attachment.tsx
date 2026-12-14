"use client";

import Image from "next/image";
import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, BarChart3, Download, Eye, FileSpreadsheet, FileText } from "lucide-react";
import type { components } from "@/generated/api";
import { parseModelContract } from "@/contracts/model-contract";
import { ApiError } from "@/client/request-scope";
import { AnalysisMarkdown } from "./analysis-markdown";
import { useDocumentSession } from "./shell/session-boundary";
import { Modal } from "./ui/dialog";

type PublicArtifact = components["schemas"]["PublicArtifact"];
type DashboardDocumentV1 = components["schemas"]["DashboardDocumentV1"];
type DashboardWidgetV1 = components["schemas"]["DashboardWidgetV1"];

const SOURCE_DENIED_NOTICE =
  "当前账号缺少该产物所依赖数据来源的读取权限，已清除本地缓存预览。请联系工作区管理员核对数据连接与区域/列级授权后重新查询。";

/** 从服务端 Content-Disposition 响应头解析规范文件名（优先 RFC 5987 UTF-8 编码）。 */
function parseFilename(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const star = header.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1].trim());
    } catch {
      return fallback;
    }
  }
  const plain = header.match(/filename\s*=\s*"([^"]+)"/i);
  return plain?.[1]?.trim() || fallback;
}

/** 仅作用于创建时只读快照的本地行过滤（严禁触发任何二次查库或远端请求）。 */
function filterSnapshotRows(
  rows: unknown[][] | undefined,
  activeFilters: Record<string, string>,
): unknown[][] {
  if (!rows?.length) return [];
  const selected = Object.values(activeFilters).filter(Boolean);
  if (selected.length === 0) return rows;
  return rows.filter((row) => {
    const cells = row.map((cell) => String(cell ?? ""));
    return selected.every((needle) =>
      cells.some((cell) => cell === needle || cell.includes(needle)),
    );
  });
}

/** 将单元格解析为有限数值，用于条形图与折线图本地绘制。 */
function asFiniteNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string") {
    const cleaned = value.replace(/[,，%\s]/g, "");
    if (!cleaned) return null;
    const parsed = Number(cleaned);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

/** 白名单只读看板组件渲染器（仅支持 metric / table / bar / line，拒绝脚本与原始 HTML）。 */
function DashboardWidgetView({
  widget,
  activeFilters,
}: {
  widget: DashboardWidgetV1;
  activeFilters: Record<string, string>;
}) {
  const rows = useMemo(
    () => filterSnapshotRows(widget.rows, activeFilters),
    [widget.rows, activeFilters],
  );
  const columns = widget.columns ?? [];

  if (widget.status === "missing" || widget.status === "empty") {
    return (
      <article className="delivery-widget-card">
        <h4>{widget.title}</h4>
        <p className="muted">
          {widget.status === "missing" ? "数据缺失，暂无可展示指标。" : "当前范围内暂无记录。"}
        </p>
        {widget.note && <small className="muted">{widget.note}</small>}
      </article>
    );
  }

  if (widget.kind === "metric") {
    return (
      <article className="delivery-widget-card">
        <h4>{widget.title}</h4>
        <div className="delivery-metric-value">
          {widget.value ?? "—"}
          {widget.unit ? <small> {widget.unit}</small> : null}
        </div>
        {widget.delta && <span className="muted">变动：{widget.delta}</span>}
        {widget.note && <small className="muted">{widget.note}</small>}
      </article>
    );
  }

  if (widget.kind === "table") {
    return (
      <article className="delivery-widget-card delivery-widget-wide">
        <h4>{widget.title}</h4>
        {rows.length === 0 ? (
          <p className="muted">当前快照筛选条件下无匹配明细。</p>
        ) : (
          <div className="delivery-table-wrap">
            <table>
              {columns.length > 0 && (
                <thead>
                  <tr>
                    {columns.map((col, idx) => (
                      <th key={idx}>{col}</th>
                    ))}
                  </tr>
                </thead>
              )}
              <tbody>
                {rows.map((row, rIdx) => (
                  <tr key={rIdx}>
                    {row.map((cell, cIdx) => (
                      <td key={cIdx}>{cell === null || cell === undefined ? "—" : String(cell)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {widget.note && <small className="muted">{widget.note}</small>}
      </article>
    );
  }

  // bar 与 line 共用前两列（标签 + 数值）进行纯本地安全绘制
  const points = rows
    .map((row) => ({
      label: String(row[0] ?? ""),
      value: asFiniteNumber(row[1]),
    }))
    .filter((pt): pt is { label: string; value: number } => pt.value !== null);

  if (widget.kind === "bar") {
    const maxAbs = Math.max(...points.map((p) => Math.abs(p.value)), 1);
    return (
      <article className="delivery-widget-card delivery-widget-wide">
        <h4>
          {widget.title}
          {widget.unit ? <small className="muted">（{widget.unit}）</small> : null}
        </h4>
        {points.length === 0 ? (
          <p className="muted">当前快照筛选条件下暂无数值条目。</p>
        ) : (
          <div className="delivery-bars">
            {points.map((pt, idx) => {
              const pct = Math.max(2, Math.round((Math.abs(pt.value) / maxAbs) * 100));
              return (
                <div className="delivery-bar-row" key={idx}>
                  <span title={pt.label}>{pt.label}</span>
                  <div className="delivery-bar-track" aria-hidden="true">
                    <div className="delivery-bar-fill" style={{ width: `${pct}%` }} />
                  </div>
                  <strong>{pt.value.toLocaleString("zh-CN")}</strong>
                </div>
              );
            })}
          </div>
        )}
        {widget.note && <small className="muted">{widget.note}</small>}
      </article>
    );
  }

  // line：纯本地静态 SVG 折线图，不引入任何脚本或外链
  const width = 420;
  const height = 160;
  const padX = 28;
  const padY = 20;
  const values = points.map((p) => p.value);
  const minVal = values.length ? Math.min(...values) : 0;
  const maxVal = values.length ? Math.max(...values) : 1;
  const span = maxVal - minVal || 1;
  const coords = points.map((pt, idx) => {
    const x =
      points.length === 1 ? width / 2 : padX + (idx / (points.length - 1)) * (width - padX * 2);
    const y = height - padY - ((pt.value - minVal) / span) * (height - padY * 2);
    return { ...pt, x, y };
  });

  return (
    <article className="delivery-widget-card delivery-widget-wide">
      <h4>
        {widget.title}
        {widget.unit ? <small className="muted">（{widget.unit}）</small> : null}
      </h4>
      {coords.length === 0 ? (
        <p className="muted">当前快照筛选条件下暂无趋势数据点。</p>
      ) : (
        <>
          <svg
            className="delivery-line-svg"
            viewBox={`0 0 ${width} ${height}`}
            role="img"
            aria-label={`${widget.title} 趋势折线图`}
          >
            <polyline
              fill="none"
              stroke="var(--primary)"
              strokeWidth="2.5"
              points={coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ")}
            />
            {coords.map((c, idx) => (
              <circle key={idx} cx={c.x} cy={c.y} r="3.5" fill="var(--primary)">
                <title>{`${c.label}: ${c.value}`}</title>
              </circle>
            ))}
          </svg>
          <div className="delivery-line-legend">
            {coords.map((c, idx) => (
              <span key={idx}>
                {c.label}: <strong>{c.value.toLocaleString("zh-CN")}</strong>
              </span>
            ))}
          </div>
        </>
      )}
      {widget.note && <small className="muted">{widget.note}</small>}
    </article>
  );
}

/** 统一渲染四类受管持久化产物（看板 JSON、经营报告 Markdown、CSV 导出与 PNG 图表）。 */
export function DeliveryAttachment({
  runId,
  scope,
  artifact,
}: {
  runId: string;
  scope: { tenantId: string; workspaceId: string };
  artifact: PublicArtifact;
}) {
  const api = useDocumentSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dashboardOpen, setDashboardOpen] = useState(false);
  const [dashboardDoc, setDashboardDoc] = useState<DashboardDocumentV1 | null>(null);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [reportOpen, setReportOpen] = useState(false);
  const [reportText, setReportText] = useState<string | null>(null);
  const activeFetchRef = useRef<AbortController | null>(null);

  // 组件卸载时中止未决拉取，避免切换会话后回写过期状态
  useEffect(() => {
    return () => {
      activeFetchRef.current?.abort();
    };
  }, []);

  const query = new URLSearchParams(scope).toString();
  const rawHref = `/api/web/v1/analysis/runs/${runId}/artifacts/${artifact.id}?${query}`;
  const sizeLabel = `${Math.max(1, Math.ceil(artifact.byteSize / 1024))} KiB`;

  // 统一下载逻辑：实时经由 BFF 复核来源权限，401 引导重登，403 时清掉旧预览并提示受限
  async function downloadVerified() {
    if (busy) return;
    activeFetchRef.current?.abort();
    const controller = new AbortController();
    activeFetchRef.current = controller;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(rawHref, {
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        signal: controller.signal,
      });
      if (response.status === 401) {
        setDashboardDoc(null);
        setReportText(null);
        setError("登录状态已失效，请重新登录后再下载。");
        return;
      }
      if (response.status === 403) {
        setDashboardDoc(null);
        setReportText(null);
        setError(SOURCE_DENIED_NOTICE);
        return;
      }
      if (!response.ok) {
        let message = "产物下载失败，请稍后重试。";
        try {
          const payload = (await response.json()) as { error?: { message?: string } };
          if (payload?.error?.message) message = payload.error.message;
        } catch {
          // 忽略非 JSON 错误体
        }
        setError(message);
        return;
      }
      const blob = await response.blob();
      const filename = parseFilename(response.headers.get("content-disposition"), artifact.name);
      api.download(blob, filename);
    } catch (cause) {
      if (!(cause instanceof DOMException && cause.name === "AbortError")) {
        setError("网络连接异常，下载未完成，请重试。");
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  // 打开或重开看板：调用类型化 /dashboard 端点并做契约校验与来源撤权清理
  async function openDashboard() {
    if (busy) return;
    setBusy(true);
    setError("");
    setDashboardOpen(true);
    try {
      const raw = await api.request(
        `analysis/runs/${runId}/artifacts/${artifact.id}/dashboard?${query}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
      const parsed = parseModelContract<DashboardDocumentV1>("DashboardDocumentV1", raw);
      setDashboardDoc(parsed);
      setFilters({});
    } catch (cause) {
      // 来源失权时强制清空已有快照，防止在页面中残留过期数据
      setDashboardDoc(null);
      if (cause instanceof ApiError && cause.status === 403) {
        setError(SOURCE_DENIED_NOTICE);
      } else {
        setError(cause instanceof Error ? cause.message : "重新打开看板失败，请重试。");
      }
    } finally {
      setBusy(false);
    }
  }

  // 打开经营报告预览：与下载读取完全相同的 UTF-8 字节流
  async function openReport() {
    if (busy) return;
    activeFetchRef.current?.abort();
    const controller = new AbortController();
    activeFetchRef.current = controller;
    setBusy(true);
    setError("");
    setReportOpen(true);
    try {
      const response = await fetch(rawHref, {
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        signal: controller.signal,
      });
      if (response.status === 401) {
        setReportText(null);
        setError("登录状态已失效，请重新登录后查看。");
        return;
      }
      if (response.status === 403) {
        setReportText(null);
        setError(SOURCE_DENIED_NOTICE);
        return;
      }
      if (!response.ok) {
        setReportText(null);
        setError("读取经营报告失败，请稍后重试。");
        return;
      }
      setReportText(await response.text());
    } catch (cause) {
      if (!(cause instanceof DOMException && cause.name === "AbortError")) {
        setReportText(null);
        setError("网络连接异常，未能加载报告正文。");
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  if (artifact.mediaType === "image/png") {
    return (
      <figure className="analysis-chart">
        <Image src={rawHref} unoptimized width={768} height={512} alt="Python 分析图表" />
        <figcaption>
          <span>分析图表 · PNG · {sizeLabel}</span>
          <a href={rawHref} download={artifact.name}>
            下载图表
          </a>
        </figcaption>
      </figure>
    );
  }

  const isDashboard =
    artifact.mediaType === "application/json" || artifact.documentKind === "dashboard";
  const isReport = artifact.mediaType === "text/markdown" || artifact.documentKind === "report";

  return (
    <div className="delivery-card" data-kind={artifact.documentKind ?? artifact.mediaType}>
      <div className="delivery-card-head">
        <span className="delivery-card-icon" aria-hidden="true">
          {isDashboard ? (
            <BarChart3 size={18} />
          ) : isReport ? (
            <FileText size={18} />
          ) : (
            <FileSpreadsheet size={18} />
          )}
        </span>
        <div className="delivery-card-info">
          <strong>{artifact.name}</strong>
          <small className="muted">
            {isDashboard
              ? "只读看板快照 · JSON"
              : isReport
                ? "经营分析报告 · Markdown"
                : "数据导出 · CSV"}{" "}
            · {sizeLabel}
          </small>
        </div>
        <div className="delivery-card-actions">
          {isDashboard && (
            <button
              type="button"
              className="secondary compact"
              disabled={busy}
              onClick={openDashboard}
            >
              <Eye size={14} aria-hidden="true" />
              打开看板
            </button>
          )}
          {isReport && (
            <button
              type="button"
              className="secondary compact"
              disabled={busy}
              onClick={openReport}
            >
              <Eye size={14} aria-hidden="true" />
              打开报告
            </button>
          )}
          <button
            type="button"
            className="secondary compact"
            disabled={busy}
            onClick={downloadVerified}
          >
            <Download size={14} aria-hidden="true" />
            {isReport ? "下载报告" : isDashboard ? "下载 JSON" : "下载 CSV"}
          </button>
        </div>
      </div>

      {error && (
        <p className="ui-notice" data-tone="danger" role="alert">
          <AlertTriangle size={15} aria-hidden="true" />
          <span>{error}</span>
        </p>
      )}

      {isDashboard && (
        <Modal
          open={dashboardOpen}
          onClose={() => setDashboardOpen(false)}
          wide
          title={dashboardDoc?.title ?? artifact.name}
          description={
            dashboardDoc
              ? `数据范围：${dashboardDoc.scopeLabel} · 截至 ${dashboardDoc.asOf}（仅对创建时只读快照做本地筛选）`
              : "正在校验当前来源授权并加载只读看板快照…"
          }
        >
          {busy && !dashboardDoc && <p className="muted">正在加载看板快照…</p>}
          {error && (
            <p className="ui-notice" data-tone="danger" role="alert">
              <AlertTriangle size={15} aria-hidden="true" />
              <span>{error}</span>
            </p>
          )}
          {dashboardDoc && (
            <div className="delivery-modal-body">
              {dashboardDoc.filters && dashboardDoc.filters.length > 0 && (
                <div className="delivery-filters" role="group" aria-label="快照本地筛选器">
                  {dashboardDoc.filters.map((flt) => (
                    <label key={flt.key}>
                      <span>{flt.label}</span>
                      <select
                        value={filters[flt.key] ?? ""}
                        onChange={(e) =>
                          setFilters((prev) => ({ ...prev, [flt.key]: e.target.value }))
                        }
                      >
                        <option value="">全部</option>
                        {(flt.options ?? []).map((opt) => (
                          <option key={opt} value={opt}>
                            {opt}
                          </option>
                        ))}
                      </select>
                    </label>
                  ))}
                </div>
              )}
              <div className="delivery-dashboard-grid">
                {dashboardDoc.widgets.map((widget) => (
                  <DashboardWidgetView key={widget.id} widget={widget} activeFilters={filters} />
                ))}
              </div>
              <div className="dialog-actions">
                <button type="button" className="secondary" onClick={() => setDashboardOpen(false)}>
                  关闭
                </button>
                <button type="button" onClick={downloadVerified} disabled={busy}>
                  <Download size={14} aria-hidden="true" />
                  下载看板 JSON
                </button>
              </div>
            </div>
          )}
        </Modal>
      )}

      {isReport && (
        <Modal
          open={reportOpen}
          onClose={() => setReportOpen(false)}
          wide
          title={artifact.name}
          description="正文与下载文件共用同一份 UTF-8 内容与服务端 SHA-256 校验。"
        >
          {busy && reportText === null && <p className="muted">正在校验权限并加载报告正文…</p>}
          {error && (
            <p className="ui-notice" data-tone="danger" role="alert">
              <AlertTriangle size={15} aria-hidden="true" />
              <span>{error}</span>
            </p>
          )}
          {reportText !== null && (
            <div className="delivery-modal-body">
              <div className="delivery-report-preview">
                <AnalysisMarkdown source={reportText} embedded />
              </div>
              <div className="dialog-actions">
                <button type="button" className="secondary" onClick={() => setReportOpen(false)}>
                  关闭
                </button>
                <button type="button" onClick={downloadVerified} disabled={busy}>
                  <Download size={14} aria-hidden="true" />
                  下载 Markdown 报告
                </button>
              </div>
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}
