"use client";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { X } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { problem } from "@/features/memory";
export type Client = {
  request: ReturnType<typeof useDocumentSession>["request"];
  scope: string;
  revision: number;
  refresh: () => void;
  href: (key: string) => string;
};
export const full = (c: Client, path: string) =>
  "memory/ops/" + path + (path.includes("?") ? "&" : "?") + c.scope;
export function useRead<T>(c: Client, path: string, interval = 0) {
  const { request, revision } = c;
  const [state, set] = useState<{ name: string; value?: T; message?: string }>({ name: "" });
  const name = full(c, path);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const value = await request<T>(name, "GET", undefined, {
          signal: controller.signal,
          retainOnNotFound: true,
        });
        if (!controller.signal.aborted) set({ name, value });
      } catch (err) {
        if (!controller.signal.aborted) set({ name, message: problem(err) });
      }
      if (interval && !controller.signal.aborted) timer = setTimeout(load, interval);
    }
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [request, revision, name, interval, path]);
  return state.name === name ? state : { name };
}
export function useWrite(c: Client) {
  const [busy, set] = useState(false),
    [error, fail] = useState("");
  async function save<T>(path: string, body: unknown, method = "POST") {
    if (busy) return;
    set(true);
    fail("");
    try {
      const result = await c.request<T>(full(c, path), method, body, {
        timeoutMs: 12000,
        retainOnNotFound: true,
      });
      c.refresh();
      return result;
    } catch (err) {
      fail(problem(err));
    } finally {
      set(false);
    }
  }
  return { save, busy, error, clear: () => fail("") };
}
export function Pending({ message, retry }: { message?: string; retry: () => void }) {
  return (
    <div className="mo-panel" role="status">
      {message ? (
        <>
          {message} <button onClick={retry}>重试</button>
        </>
      ) : (
        "正在读取工作区…"
      )}
    </div>
  );
}
export function Dialog({
  title,
  close,
  children,
  wide = false,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    // 普通 effect 的清理可能晚于节点移除。先关闭模态框并恢复发起按钮的键盘焦点。
    const trigger = document.activeElement;
    const node = ref.current!;
    node.showModal();
    return () => {
      node.close();
      if (trigger instanceof HTMLElement && trigger.isConnected)
        trigger.focus({ preventScroll: true });
    };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      className={wide ? "mo-wide" : ""}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <header>
        <h2>{title}</h2>
        <button aria-label="关闭" onClick={close}>
          <X size={16} />
        </button>
      </header>
      {children}
    </dialog>
  );
}
export const pct = (n?: number | null) => (n == null ? "暂无样本" : Number(n.toFixed(2)) + "%");
export const time = (t?: string | null) =>
  t ? new Date(t).toLocaleString("zh-CN", { hour12: false }) : "—";
export const notice =
  "删除后不可恢复。系统将在同一事务内原地清零原文、依据、标签与向量索引，截断版本链禁止旧版本恢复并失效派生摘要，保留脱敏指纹 90 天内不再自动重抽，同步出具删除回执。";
export function Pick({
  label,
  value,
  options,
  change,
  all,
}: {
  label: string;
  value: string;
  options: Record<string, string>;
  change: (key: string) => void;
  all?: string;
}) {
  return (
    <select aria-label={label} value={value} onChange={(e) => change(e.target.value)}>
      {all && <option value="">{all}</option>}
      {Object.entries(options).map(([k, name]) => (
        <option key={k} value={k}>
          {name}
        </option>
      ))}
    </select>
  );
}
