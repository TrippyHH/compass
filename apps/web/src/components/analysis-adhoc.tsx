"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2, Play, X } from "lucide-react";
import { useDocumentSession } from "./shell/session-boundary";
import type { AdhocQueryResponse, RetailCatalog } from "@/contracts/analysis-run";

/**
 * 受控临时查数面板：展示当前零售连接授权的表与字段，并执行一条只读 SELECT。
 * 服务端负责只读身份、单语句、50 行与 4 KiB 上限；这里只负责输入与展示。
 */
export function AnalysisAdhocPanel({
  tenantId,
  workspaceId,
  onClose,
}: {
  tenantId: string;
  workspaceId: string;
  onClose: () => void;
}) {
  const api = useDocumentSession();
  const dialog = useRef<HTMLDivElement>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const [catalog, setCatalog] = useState<RetailCatalog | null>(null);
  const [catalogError, setCatalogError] = useState("");
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<AdhocQueryResponse | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const loadCatalog = useCallback(async () => {
    setCatalogError("");
    try {
      const params = new URLSearchParams({ tenantId, workspaceId });
      const value = await api.request<RetailCatalog>(
        `analysis/retail/catalog?${params.toString()}`,
      );
      setCatalog(value);
      setSql((current) => {
        if (current || !value.tables.length) return current;
        const first = value.tables[0];
        return `select * from ${value.schema_name}.${first.name} limit 5`;
      });
    } catch (cause) {
      setCatalogError(cause instanceof Error ? cause.message : "授权目录加载失败。");
    }
  }, [api, tenantId, workspaceId]);

  // 首次打开时异步拉取目录；只在回调里写状态，避免 effect 内同步级联渲染。
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const params = new URLSearchParams({ tenantId, workspaceId });
        const value = await api.request<RetailCatalog>(
          `analysis/retail/catalog?${params.toString()}`,
        );
        if (cancelled) return;
        setCatalog(value);
        setSql((current) => {
          if (current || !value.tables.length) return current;
          const first = value.tables[0];
          return `select * from ${value.schema_name}.${first.name} limit 5`;
        });
      } catch (cause) {
        if (!cancelled)
          setCatalogError(cause instanceof Error ? cause.message : "授权目录加载失败。");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [api, tenantId, workspaceId]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    window.setTimeout(() => textarea.current?.focus(), 0);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function execute() {
    const value = sql.trim();
    if (!value || loading) return;
    setLoading(true);
    setError("");
    setResult(null);
    try {
      const response = await api.request<AdhocQueryResponse>(
        "analysis/retail/query",
        "POST",
        { tenantId, workspaceId, sql: value },
        25_000,
      );
      setResult(response);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "查询未能完成，请检查 SQL。");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div
      className="adhoc-backdrop"
      onMouseDown={(event) => {
        if (!dialog.current?.contains(event.target as Node)) onClose();
      }}
    >
      <div
        ref={dialog}
        className="adhoc-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="adhoc-title"
      >
        <header>
          <div>
            <h3 id="adhoc-title">临时查数</h3>
            <p className="muted">
              当前零售只读连接授权的表与字段；只允许一条 SELECT，最多 50 行、4 KiB。
            </p>
          </div>
          <button type="button" className="icon-button" aria-label="关闭临时查数" onClick={onClose}>
            <X size={16} />
          </button>
        </header>

        <section className="adhoc-catalog" aria-label="授权范围">
          {catalogError && (
            <p role="alert" className="error">
              {catalogError}{" "}
              <button className="secondary compact" onClick={() => void loadCatalog()}>
                重试
              </button>
            </p>
          )}
          {!catalog && !catalogError && <p className="muted">正在读取授权范围…</p>}
          {catalog && (
            <>
              <p className="muted">
                {catalog.schema_name} · {catalog.release} · {catalog.tables.length} 张表
                {catalog.truncated ? "（已截断）" : ""}
              </p>
              <div className="adhoc-tables">
                {catalog.tables.map((table) => (
                  <details key={table.name}>
                    <summary>{table.name}</summary>
                    <ul>
                      {table.columns.map((column) => (
                        <li key={column.name}>
                          <code>{column.name}</code>
                          <small className="muted">{column.data_type}</small>
                        </li>
                      ))}
                    </ul>
                  </details>
                ))}
              </div>
            </>
          )}
        </section>

        <section className="adhoc-editor" aria-label="查询编辑器">
          <label htmlFor="adhoc-sql">只读 SQL</label>
          <textarea
            id="adhoc-sql"
            ref={textarea}
            value={sql}
            onChange={(event) => setSql(event.target.value)}
            spellCheck={false}
            maxLength={8000}
            placeholder="select * from core.channel_product_daily limit 5"
          />
          <div className="adhoc-actions">
            <span className="muted">写操作、多语句和越权读取会被拒绝。</span>
            <button
              type="button"
              className="primary compact"
              onClick={() => void execute()}
              disabled={!sql.trim() || loading}
            >
              {loading ? <Loader2 size={14} className="spin" /> : <Play size={14} />} 执行查询
            </button>
          </div>
        </section>

        {error && (
          <p role="alert" className="error">
            <AlertTriangle size={14} aria-hidden /> {error}
          </p>
        )}

        {result && (
          <section className="adhoc-result" aria-label="查询结果">
            <p className="muted">
              {result.row_count} 行 · {result.duration_ms} 毫秒
              {result.truncated ? " · 结果已截断" : ""}
            </p>
            <div className="adhoc-table-scroll">
              <table>
                <caption className="visually-hidden">临时查询结果</caption>
                <thead>
                  <tr>
                    {result.columns.map((column) => (
                      <th key={column.name} scope="col" title={column.data_type}>
                        {column.name}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {result.rows.map((row, index) => (
                    <tr key={index}>
                      {row.map((value, position) => (
                        <td key={position}>{value || "—"}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {result.rows.length === 0 && <p className="muted">查询成功，没有返回行。</p>}
          </section>
        )}
      </div>
    </div>
  );
}
