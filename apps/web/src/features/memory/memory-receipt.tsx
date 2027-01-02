"use client";
import { useEffect, useState } from "react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { type Item, type Listing, problem } from "./model";
import "./memory.css";

function Undo({ item }: { item: Item }) {
  const api = useDocumentSession();
  const [state, setState] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function undo() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await api.request<{ restored_id?: string }>(
        "memory/items/" + item.id + "?undo=true",
        "DELETE",
        {},
        { retainOnNotFound: true },
      );
      setState(result.restored_id ? "已撤销，已恢复上一版本" : "已撤销");
    } catch (e) {
      setError(problem(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div role="status" className="memo-receipt">
      {state || (
        <>
          <span title={item.content}>
            已记住
            {item.version > 1
              ? "（v" + item.version + " 替代 v" + (item.version - 1) + "）"
              : ""} · {item.content.slice(0, 42)}
            {item.content.length > 42 ? "…" : ""}
          </span>
          <button type="button" disabled={busy} onClick={undo}>
            撤销
          </button>
          {error}
        </>
      )}
    </div>
  );
}

export function MemoryReceipt({ runId }: { runId: string }) {
  const api = useDocumentSession();
  const [items, setItems] = useState<Item[]>([]);
  useEffect(() => {
    // 仅对本轮实际落库且仍生效的显式写入提供撤销，不能依赖模型回复中的“记住了”。
    const controller = new AbortController();
    const query = new URLSearchParams({ source_type: "explicit", source_run_id: runId });
    api
      .request<Listing>("memory/items?" + query, "GET", undefined, {
        signal: controller.signal,
        retainOnNotFound: true,
      })
      .then((result) => {
        if (!controller.signal.aborted) setItems(result.items);
      })
      .catch(() => {
        /* 记忆不可用时保留完整的分析结果。 */
      });
    return () => controller.abort();
  }, [api, runId]);
  return items.map((item) => <Undo item={item} key={item.id} />);
}
