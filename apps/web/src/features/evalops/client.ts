import { useEffect, useMemo, useState } from "react";
import type { DocumentSession } from "@/client/request-scope";
import { ApiError } from "@/client/request-scope";
import type { EvalCase, EvalDetail } from "@/contracts/evalops";

export type Scope = { tenantId: string; workspaceId: string };

export function evalClient(session: DocumentSession, scope: Scope) {
  const url = (path: string) =>
    "evalops/" + path + (path.includes("?") ? "&" : "?") + new URLSearchParams(scope);
  return {
    get<T>(path: string, signal: AbortSignal) {
      return session.request<T>(url(path), "GET", undefined, { signal, retainOnNotFound: true });
    },
    writeSet<T>(command: Record<string, unknown>, signal: AbortSignal) {
      return session.request<T>(url("sets"), "POST", command, {
        signal,
        retainOnNotFound: true,
        retainOnForbidden: true,
      });
    },
    confirm(input: { run_id: string; revision: string; scenario?: string }, signal: AbortSignal) {
      return session.request<EvalDetail>(
        url("cases"),
        "POST",
        { ...input, kind: "run" },
        {
          signal,
          retainOnNotFound: true,
        },
      );
    },
  };
}
export type SetClient = ReturnType<typeof evalClient>;
export type Client = Pick<SetClient, "get" | "confirm">;
export type Address = Pick<EvalCase, "case_id" | "case_version">;
export const address = ({ case_id, case_version }: Address) =>
  `cases/${encodeURIComponent(case_id)}/${case_version}`;
export function messageFor(error: unknown) {
  return error instanceof ApiError ? error.message : "来源暂不可用，请重试。";
}

// 路径或代次变化后立即隐藏旧结果，清理时取消旧请求，防止晚到响应覆盖新选择。
export function useRead<T>(client: Client, path: string, delay = 0) {
  const [revision, reload] = useState(0);
  // 条件 A → B → A 快速切换时，第二次 A 也需要重新验权。
  const request = useMemo(() => ({ client, path, revision }), [client, path, revision]);
  const [result, setResult] = useState<{
    request: typeof request;
    value?: T;
    error?: string;
  }>();
  useEffect(() => {
    const c = new AbortController();
    const read = () =>
      request.client.get<T>(request.path, c.signal).then(
        (value) => {
          if (!c.signal.aborted) setResult({ request, value });
        },
        (error) => {
          if (!c.signal.aborted) setResult({ request, error: messageFor(error) });
        },
      );
    const timer = delay ? setTimeout(read, delay) : undefined;
    if (!delay) void read();
    return () => {
      clearTimeout(timer);
      c.abort();
    };
  }, [request, delay]);
  const current = result?.request === request ? result : undefined;
  return { value: current?.value, error: current?.error, retry: () => reload((v) => v + 1) };
}
