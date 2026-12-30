"use client";

import { useEffect, useRef, useState } from "react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type { components } from "@/generated/api";

type Card = components["schemas"]["McpAppRef"];
export function GatewayCard({
  card,
  scope,
}: {
  card: Card;
  scope: { tenantId: string; workspaceId: string };
}) {
  const api = useDocumentSession();
  const ref = useRef<HTMLIFrameElement>(null);
  const [html, setHtml] = useState(""),
    [height, setHeight] = useState(380),
    [failed, setFailed] = useState(false),
    [attempt, retry] = useState(0);
  const { title, serverSlug, resourceUri, traceId } = card;
  const query = new URLSearchParams(scope).toString();
  const args = JSON.stringify(card.initialArgs);
  useEffect(() => {
    const controller = new AbortController(),
      options = { signal: controller.signal };
    const receive = async (e: MessageEvent) => {
      // sandbox 的文档来源为 null。还必须核对具体窗口，防止同页另一张卡片串用能力。
      if (
        !ref.current ||
        e.source !== ref.current.contentWindow ||
        e.origin !== "null" ||
        e.data?.jsonrpc !== "2.0"
      )
        return;
      const { id, method, params } = e.data;
      if (method === "ui/notifications/size-changed") {
        if (Number.isFinite(params?.height)) setHeight(Math.max(200, Math.min(780, params.height)));
        return;
      }
      if (!Number.isSafeInteger(id)) return;
      const reply = (value: object) => {
        if (!controller.signal.aborted && ref.current?.contentWindow === e.source)
          ref.current?.contentWindow?.postMessage({ jsonrpc: "2.0", id, ...value }, "*");
      };
      try {
        if (method === "ui/initialize") {
          reply({
            result: {
              initialized: true,
              initialArgs: JSON.parse(args),
              theme: document.documentElement.dataset.theme ?? "light",
            },
          });
        } else if (method === "tools/call") {
          const result = await api.request(
            "mcp-gateway/app-bridge?" + query + "&traceId=" + encodeURIComponent(traceId),
            "POST",
            { name: params.name, arguments: params.arguments, serverSlug },
            options,
          );
          reply({ result });
        } else if (
          method === "context/update" &&
          typeof params?.text === "string" &&
          params.text.length <= 1000
        ) {
          // 只填入草稿，保留用户确认和发送的时机。
          window.dispatchEvent(new CustomEvent("compass:gateway-note", { detail: params.text }));
          reply({ result: { synced: true } });
        } else reply({ error: { code: -32601, message: "未授权的方法" } });
      } catch {
        reply({
          error: {
            code: -32003,
            message: "网关治理策略已拦截本次工具调用（原因：权限或参数不符合策略）。",
          },
        });
      }
    };
    window.addEventListener("message", receive);
    api
      .request<{ html: string }>(
        "mcp-gateway/resources?" +
          query +
          "&uri=" +
          encodeURIComponent(resourceUri) +
          "&traceId=" +
          encodeURIComponent(traceId),
        "GET",
        undefined,
        options,
      )
      .then((data) => setHtml(data.html))
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => {
      controller.abort();
      window.removeEventListener("message", receive);
    };
  }, [api, args, serverSlug, query, resourceUri, traceId, attempt]);
  if (failed)
    return (
      <button
        type="button"
        onClick={() => {
          setFailed(false);
          retry((n) => n + 1);
        }}
      >
        应用暂不可用，重新加载{title}
      </button>
    );
  return html ? (
    <iframe
      ref={ref}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      title={title}
      srcDoc={html}
      height={height}
      style={{
        display: "block",
        width: "100%",
        border: "1px solid var(--border)",
        borderRadius: 12,
        marginBlock: 12,
      }}
    />
  ) : (
    <p role="status">正在加载{title}…</p>
  );
}
