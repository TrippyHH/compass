"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/client/request-scope";
import type { AnalysisRunScope, WorkflowAssetRef } from "@/client/analysis-run";
import type { components } from "@/generated/api";
import { UiCodeBlock } from "./ui/code-block";
import { AppLink } from "./shell/app-link";
import { useDocumentSession } from "./shell/session-boundary";

const ignoreAvailability = () => {};

type Asset = components["schemas"]["WorkflowAssetView"];
type Assets = components["schemas"]["WorkflowAssetList"];

export function AnalysisWorkflows({
  scope,
  allowed,
  busy = false,
  refreshKey,
  onAvailable = ignoreAvailability,
  onUse,
  analysisHref,
}: {
  scope?: AnalysisRunScope;
  allowed: boolean;
  busy?: boolean;
  refreshKey?: string;
  onAvailable?: (available: boolean) => void;
  analysisHref?: string;
  onUse?: (name: string, ref: WorkflowAssetRef) => void;
}) {
  const api = useDocumentSession();
  const heading = useRef<HTMLHeadingElement>(null);
  const [items, setItems] = useState<Asset[] | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [selected, setSelected] = useState<Asset | null>(null);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [changing, setChanging] = useState(false);
  const [baseline, setBaseline] = useState({ start: "2025-11-17", end: "2025-11-24" });
  const [current, setCurrent] = useState({ start: "2025-11-24", end: "2025-12-01" });
  const tenantId = scope?.tenantId;
  const workspaceId = scope?.workspaceId;

  const path = useCallback(
    (id?: string, cursor?: string) => {
      const query = new URLSearchParams({ tenantId: tenantId!, workspaceId: workspaceId! });
      if (cursor) query.set("cursor", cursor);
      return `analysis/workflows${id ? `/${id}` : ""}?${query}`;
    },
    [tenantId, workspaceId],
  );

  const load = useCallback(
    async (signal?: AbortSignal, cursor?: string) => {
      const response = await api.request<Assets>(path(undefined, cursor), "GET", undefined, {
        retainOnNotFound: true,
        signal,
      });
      if (signal?.aborted) return;
      setItems((old) => (cursor ? [...(old ?? []), ...response.items] : response.items));
      setNextCursor(response.nextCursor ?? null);
      onAvailable(true);
    },
    [api, path, onAvailable],
  );

  useEffect(() => {
    if (!allowed || !tenantId || !workspaceId) return;
    const abort = new AbortController();
    void Promise.resolve()
      .then(() => load(abort.signal))
      .catch((failure: unknown) => {
        if (abort.signal.aborted) return;
        if (!(failure instanceof ApiError && failure.status === 404)) {
          setError("工作流暂时无法加载。");
        }
      });
    return () => abort.abort();
  }, [allowed, tenantId, workspaceId, load, refreshKey]);

  useEffect(
    () =>
      api.onClear(() => {
        setItems(null);
        setSelected(null);
        setName("");
        setError("");
        onAvailable(false);
      }),
    [api, onAvailable],
  );

  const selectedId = selected?.assetId;
  useEffect(() => {
    if (selectedId && analysisHref) heading.current?.focus();
  }, [selectedId, analysisHref]);

  if (items === null) return null;

  async function open(id: string) {
    setChanging(true);
    setError("");
    try {
      const asset = await api.request<Asset>(path(id), "GET", undefined, {
        retainOnNotFound: true,
      });
      setSelected(asset);
      setName(asset.name);
    } catch {
      setError("无法打开此工作流，请刷新列表。");
    } finally {
      setChanging(false);
    }
  }

  async function patch(status: Asset["status"], rename = false) {
    if (!selected || !name.trim()) return;
    setChanging(true);
    setError("");
    try {
      const asset = await api.request<Asset>(
        path(selected.assetId),
        "PATCH",
        {
          status,
          name: rename ? name.trim() : selected.name,
          metadataRevision: selected.metadataRevision,
        },
        { retainOnNotFound: true },
      );
      setSelected({ ...asset, scriptSource: selected.scriptSource });
      await load();
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : "工作流修改失败。");
    } finally {
      setChanging(false);
    }
  }

  return (
    <details className="analysis-workflow-panel" open={analysisHref ? true : undefined}>
      <summary>我的工作流</summary>
      {analysisHref && <AppLink href={analysisHref}>返回分析</AppLink>}
      {items.length === 0 && <p>还没有保存的工作流。</p>}
      <ul aria-label="已保存工作流">
        {items.map((item) => (
          <li key={item.assetId}>
            <button
              type="button"
              className="secondary compact"
              disabled={changing}
              aria-current={selected?.assetId === item.assetId ? "true" : undefined}
              onClick={() => void open(item.assetId)}
            >
              {item.name} · v{item.definitionVersion} ·{" "}
              {item.status === "active" ? "已启用" : "已停用"}
            </button>
          </li>
        ))}
      </ul>
      {nextCursor && (
        <button
          type="button"
          className="secondary compact"
          onClick={() => {
            void load(undefined, nextCursor).catch(() => setError("无法加载更多工作流。"));
          }}
        >
          加载更多
        </button>
      )}
      {selected && (
        <div className="analysis-workflow-detail">
          <h3 ref={heading} tabIndex={-1}>
            {selected.name}
          </h3>
          <label>
            工作流名称
            <input value={name} maxLength={80} onChange={(event) => setName(event.target.value)} />
          </label>
          <button
            type="button"
            className="secondary compact"
            disabled={changing || !name.trim()}
            onClick={() => void patch(selected.status, true)}
          >
            改名
          </button>
          <button
            type="button"
            className="secondary compact"
            disabled={changing}
            onClick={() => void patch(selected.status === "active" ? "disabled" : "active")}
          >
            {selected.status === "active" ? "停用" : "重新启用"}
          </button>
          <details>
            <summary>查看脚本</summary>
            <UiCodeBlock
              title="编排脚本"
              language="JavaScript"
              code={selected.scriptSource ?? ""}
            />
          </details>
          {onUse && (
            <div className="analysis-workflow-dates">
              <label>
                基准期开始
                <input
                  type="date"
                  value={baseline.start}
                  onChange={(event) => setBaseline({ ...baseline, start: event.target.value })}
                />
              </label>
              <label>
                基准期结束（不含）
                <input
                  type="date"
                  value={baseline.end}
                  onChange={(event) => setBaseline({ ...baseline, end: event.target.value })}
                />
              </label>
              <label>
                本期开始
                <input
                  type="date"
                  value={current.start}
                  onChange={(event) => setCurrent({ ...current, start: event.target.value })}
                />
              </label>
              <label>
                本期结束（不含）
                <input
                  type="date"
                  value={current.end}
                  onChange={(event) => setCurrent({ ...current, end: event.target.value })}
                />
              </label>
            </div>
          )}
          {onUse && (
            <button
              type="button"
              className="secondary compact"
              disabled={busy || changing || selected.status !== "active"}
              onClick={() => {
                if (
                  !baseline.start ||
                  !current.start ||
                  baseline.start >= baseline.end ||
                  current.start >= current.end ||
                  baseline.end > current.start
                ) {
                  setError("请填写两个按时间排列且不重叠的日期区间。");
                  return;
                }
                setError("");
                onUse(selected.name, {
                  assetId: selected.assetId,
                  definitionVersion: 1,
                  baseline,
                  current,
                });
              }}
            >
              使用
            </button>
          )}
        </div>
      )}
      {error && <p role="alert">{error}</p>}
    </details>
  );
}
