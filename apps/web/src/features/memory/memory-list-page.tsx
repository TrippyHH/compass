"use client";
import { useEffect, useState } from "react";
import { Plus, Search, ArrowUpRight } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { MemoryDialog } from "./memory-dialog";
import { kinds, sources, type Action, type Listing, problem } from "./model";
import "./memory.css";

type Settings = { auto_extract_enabled: boolean };
function ExtractionSwitch() {
  const api = useDocumentSession();
  const [enabled, setEnabled] = useState<boolean>(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api
      .request<Settings>("memory/settings", "GET", undefined, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setEnabled(result.auto_extract_enabled);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(problem(e));
      });
    return () => controller.abort();
  }, [api, attempt]);
  async function change() {
    setBusy(true);
    setError("");
    try {
      const result = await api.request<Settings>("memory/settings", "PUT", {
        auto_extract_enabled: !enabled,
      });
      setEnabled(result.auto_extract_enabled);
    } catch (e) {
      setError(problem(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="memo-config">
      <div>
        <strong>自动提炼记忆</strong>
        <p>从分析中提炼偏好和有依据的结论。关闭后仍可主动保存。</p>
      </div>
      <button
        type="button"
        role="switch"
        aria-label="自动提炼记忆"
        aria-checked={!!enabled}
        onClick={change}
        disabled={busy || enabled === undefined}
      >
        <span />
      </button>
      {error && (
        <p role="alert">
          {error}{" "}
          {enabled === undefined && (
            <button
              type="button"
              onClick={() => {
                setError("");
                setAttempt((n) => n + 1);
              }}
            >
              重试
            </button>
          )}
        </p>
      )}
    </div>
  );
}
const empty = { q: "", memory_type: "", source_type: "", tag: "" };
export function MemoryListPage() {
  const api = useDocumentSession();
  const [filter, setFilter] = useState(empty),
    [expired, setExpired] = useState(false);
  const [action, setAction] = useState<Action>(),
    [revision, setRevision] = useState(0);
  const query = new URLSearchParams({
    ...filter,
    status_group: expired ? "expired" : "active",
    limit: "100",
  }).toString();
  const key = query + ":" + revision;
  const [result, setResult] = useState<{ key: string; data?: Listing; error?: string }>();
  useEffect(() => {
    // 搜索会连续换条件。取消旧请求并按查询键渲染，避免迟到结果覆盖当前筛选。
    const controller = new AbortController();
    const timer = setTimeout(
      () => {
        api
          .request<Listing>("memory/items?" + query, "GET", undefined, {
            signal: controller.signal,
          })
          .then((data) => {
            if (!controller.signal.aborted) setResult({ key, data });
          })
          .catch((e) => {
            if (!controller.signal.aborted) setResult({ key, error: problem(e) });
          });
      },
      filter.q ? 160 : 0,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [api, query, key, filter.q]);
  const refresh = () => setRevision((n) => n + 1);
  const ready = result?.key === key;
  const data = ready ? result.data : undefined;
  const filtered = Object.values(filter).some(Boolean);
  return (
    <section className="memo-page">
      <header>
        <div>
          <h1>我的记忆</h1>
          <p>{result?.data?.workspace_name ?? "当前工作区"} · 仅你可见</p>
        </div>
        <button type="button" onClick={() => setAction({ mode: "add" })}>
          <Plus size={16} />
          新增记忆
        </button>
      </header>
      <ExtractionSwitch />
      <div className="memo-filters">
        <label>
          <Search size={16} />
          <input
            type="search"
            aria-label="搜索记忆"
            maxLength={500}
            placeholder="搜索记忆"
            value={filter.q}
            onChange={(e) => setFilter({ ...filter, q: e.target.value })}
          />
        </label>
        <select
          aria-label="记忆类型"
          value={filter.memory_type}
          onChange={(e) => setFilter({ ...filter, memory_type: e.target.value })}
        >
          <option value="">全部类型</option>
          {Object.entries(kinds).map(([key, name]) => (
            <option value={key} key={key}>
              {name}
            </option>
          ))}
        </select>
        <select
          aria-label="记忆来源"
          value={filter.source_type}
          onChange={(e) => setFilter({ ...filter, source_type: e.target.value })}
        >
          <option value="">全部来源</option>
          {Object.entries(sources).map(([key, name]) => (
            <option value={key} key={key}>
              {name}
            </option>
          ))}
        </select>
      </div>
      <div className="memo-views">
        {["生效中", "已过期"].map((text, i) => (
          <button
            type="button"
            key={text}
            aria-pressed={expired === !!i}
            onClick={() => setExpired(!!i)}
          >
            {text}
          </button>
        ))}
        {filter.tag && <span>标签 · {filter.tag}</span>}
        {filtered && (
          <button type="button" onClick={() => setFilter(empty)}>
            清空筛选
          </button>
        )}
      </div>
      {!ready ? (
        <p role="status">正在读取记忆…</p>
      ) : result.error ? (
        <p role="alert">
          {result.error}{" "}
          <button type="button" onClick={refresh}>
            重试
          </button>
        </p>
      ) : !data?.items.length ? (
        <p className="memo-empty">
          {filtered
            ? "没有符合条件的记忆"
            : expired
              ? "暂无已过期的记忆"
              : "还没有记忆。可以新增一条，也可以在对话中说「记住…」。"}
        </p>
      ) : (
        data.items.map((item) => (
          <article key={item.id}>
            <header>
              <strong>{kinds[item.memory_type]}</strong>
              <span>
                {
                  sources[
                    item.source_type === "explicit" || item.source_type === "manual_ui"
                      ? item.source_type
                      : "implicit"
                  ]
                }
              </span>
              <span>v{item.version}</span>
              {item.source_session_id && data.analysis_href && (
                <a
                  href={
                    data.analysis_href + "?session=" + encodeURIComponent(item.source_session_id)
                  }
                >
                  来源会话
                  <ArrowUpRight size={14} />
                </a>
              )}
            </header>
            <p>{item.content}</p>
            <div className="memo-tags">
              {item.entity_tags.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  aria-pressed={filter.tag === tag}
                  onClick={() => setFilter({ ...filter, tag: filter.tag === tag ? "" : tag })}
                >
                  #{tag}
                </button>
              ))}
            </div>
            <footer>
              <small>
                {item.valid_from.slice(0, 10)}
                {item.valid_to ? " 至 " + item.valid_to.slice(0, 10) : " 起 · 长期有效"}
              </small>
              {!expired ? (
                <button
                  type="button"
                  className="secondary compact"
                  onClick={() => setAction({ mode: "edit", item })}
                >
                  编辑
                </button>
              ) : (
                ["business_exception", "action_tracking"].includes(item.memory_type) && (
                  <button
                    type="button"
                    className="compact"
                    onClick={() => setAction({ mode: "renew", item })}
                  >
                    续期
                  </button>
                )
              )}
              <button
                type="button"
                className="secondary compact"
                onClick={() => setAction({ mode: "delete", item })}
              >
                删除
              </button>
            </footer>
          </article>
        ))
      )}
      {action && (
        <MemoryDialog
          action={action}
          close={(changed) => {
            setAction(undefined);
            if (changed) {
              if (action.mode === "add") {
                setExpired(false);
                setFilter(empty);
              }
              refresh();
            }
          }}
        />
      )}
    </section>
  );
}
