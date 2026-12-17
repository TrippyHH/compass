"use client";
import { useEffect, useState } from "react";
import { MessageSquare, Workflow } from "lucide-react";
import type { components } from "@/generated/api";
import type { PagePayload } from "@/contracts/page";
import { runStatus } from "@/client/durable-analysis";
import { useDocumentSession } from "./session-boundary";
import { AppLink } from "./app-link";

export function ConversationList({
  payload,
  order,
}: {
  payload: PagePayload;
  order: "time" | "topic";
}) {
  const api = useDocumentSession();
  const [list, setList] = useState<components["schemas"]["SessionList"] | null>(null),
    [error, setError] = useState("");
  const scope = new URLSearchParams(payload.session.scope).toString();
  const allowed = payload.session.capabilities.includes("models.invoke");
  const target = payload.session.navigation.find((entry) => entry.id === "analysis-new")?.href;
  useEffect(() => {
    if (!target || !allowed) return;
    const controller = new AbortController();
    async function load() {
      try {
        const value = await api.request<components["schemas"]["SessionList"]>(
          `analysis/sessions?${scope}`,
          "GET",
          undefined,
          { signal: controller.signal },
        );
        if (!controller.signal.aborted) {
          setList((previous) => {
            if (!previous || previous.items.length <= value.items.length) return value;
            const fresh = new Map(value.items.map((item) => [item.sessionId, item]));
            for (const item of previous.items)
              if (!fresh.has(item.sessionId)) fresh.set(item.sessionId, item);
            return {
              items: [...fresh.values()].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)),
              nextCursor: previous.nextCursor,
            };
          });
          setError("");
        }
      } catch {
        if (!controller.signal.aborted) setError("会话列表加载失败");
      }
    }
    void load();
    const timer = setInterval(load, 10000);
    window.addEventListener("compass-sessions-changed", load);
    return () => {
      controller.abort();
      clearInterval(timer);
      window.removeEventListener("compass-sessions-changed", load);
    };
  }, [api, scope, target, allowed]);
  if (!target) return null;
  if (!allowed)
    return (
      <div className="conversation-list" data-group-by={order}>
        <p className="conversation-empty">获得模型调用权限后可查看分析会话。</p>
      </div>
    );
  const selected = new URL(payload.viewKey, "https://compass.local").searchParams.get("session");
  const items = [...(list?.items ?? [])];
  if (order === "topic") items.sort((a, b) => a.sessionType.localeCompare(b.sessionType));
  return (
    <div className="conversation-list" aria-live="polite" data-group-by={order}>
      {error && <p role="alert">{error}</p>}
      {!list && !error && <p className="conversation-empty">正在读取会话…</p>}
      {list && !items.length && <p className="conversation-empty">暂无分析会话</p>}
      {items.map((item) => (
        <AppLink
          key={item.sessionId}
          className="conversation-item"
          href={`${target}?session=${item.sessionId}`}
          aria-current={selected === item.sessionId ? "page" : undefined}
        >
          {item.iconKey === "workflow" ? (
            <Workflow size={16} aria-hidden="true" />
          ) : (
            <MessageSquare size={16} aria-hidden="true" />
          )}
          <span>
            <strong>{item.title}</strong>
            <small>
              {item.executionStatus ? runStatus[item.executionStatus] : "新会话"} ·{" "}
              {new Date(item.updatedAt).toLocaleDateString("zh-CN")}
            </small>
          </span>
        </AppLink>
      ))}
      {list?.nextCursor && (
        <button
          className="secondary compact"
          onClick={async () => {
            try {
              const next = await api.request<components["schemas"]["SessionList"]>(
                `analysis/sessions?${scope}&cursor=${encodeURIComponent(list.nextCursor!)}`,
              );
              setList({ items: [...list.items, ...next.items], nextCursor: next.nextCursor });
            } catch {
              setError("更早会话加载失败");
            }
          }}
        >
          加载更多会话
        </button>
      )}
    </div>
  );
}
