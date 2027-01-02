"use client";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { kinds, problem, type Action } from "./model";

export function MemoryDialog({
  action,
  close,
}: {
  action: Action;
  close: (changed: boolean) => void;
}) {
  const api = useDocumentSession();
  const ref = useRef<HTMLDialogElement>(null);
  const item = action.mode === "add" ? undefined : action.item;
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState(item?.content ?? "");
  const title = { add: "新增记忆", edit: "编辑记忆", renew: "续期", delete: "删除记忆" }[
    action.mode
  ];
  const deleting = action.mode === "delete",
    renew = action.mode === "renew";
  useEffect(() => {
    const node = ref.current!;
    node.showModal();
    return () => node.close();
  }, []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const date = data.get("date");
    const end = date ? String(date) + "T23:59:59Z" : null;
    if (!deleting && end && Date.parse(end) <= Date.now()) {
      setError("请选择未来的日期。");
      return;
    }
    const fields = {
      content: text.trim(),
      memory_type: data.get("type"),
      entity_tags: String(data.get("tags") ?? "")
        .split(/[,，、\s]+/)
        .map((v) => v.replace(/^#/, ""))
        .filter(Boolean),
    };
    // 仅在日期真正改变时发送，保留来自 Run 的精确失效时间。
    const dates = date === (item?.valid_to?.slice(0, 10) ?? "") ? {} : { valid_to: end };
    setBusy(true);
    setError("");
    try {
      await api.request(
        "memory/items" + (item ? "/" + item.id : ""),
        deleting ? "DELETE" : item ? "PATCH" : "POST",
        deleting ? {} : renew ? { valid_to: end, reactivate: true } : { ...fields, ...dates },
        { retainOnNotFound: true },
      );
      ref.current?.close();
      close(true);
    } catch (e) {
      setError(problem(e));
      setBusy(false);
    }
  }
  return (
    <dialog
      ref={ref}
      className="memo-dialog"
      aria-labelledby="memo-heading"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) {
          ref.current?.close();
          close(false);
        }
      }}
    >
      <form onSubmit={submit}>
        <h2 id="memo-heading">{title}</h2>
        {deleting || renew ? (
          <p>{item?.content}</p>
        ) : (
          <>
            <label>
              记忆内容
              <textarea
                rows={4}
                required
                maxLength={500}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
            </label>
            <small>{text.length} / 500</small>
            <label>
              类型
              <select name="type" defaultValue={item?.memory_type}>
                {Object.entries(kinds).map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              标签
              <input
                name="tags"
                defaultValue={item?.entity_tags.join("，")}
                placeholder="用逗号分隔，最多 8 个"
              />
            </label>
          </>
        )}
        {!deleting && (
          <>
            <label>
              有效期至
              <input
                type="date"
                name="date"
                required={renew}
                defaultValue={renew ? "" : item?.valid_to?.slice(0, 10)}
              />
            </label>
            <small>
              按 UTC 当日结束计算。{!renew && "业务例外和行动跟踪留空时从内容推算，默认 60 天。"}
            </small>
          </>
        )}
        {deleting && (
          <small>
            删除后不可恢复。系统将在同一事务内原地清零原文、依据、标签与向量索引，截断版本链禁止旧版本恢复并失效派生摘要，保留脱敏指纹
            90 天内不再自动重抽，同步出具删除回执。
          </small>
        )}
        {error && <p role="alert">{error}</p>}
        <footer>
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() => {
              ref.current?.close();
              close(false);
            }}
          >
            取消
          </button>
          <button type="submit" disabled={busy || (!deleting && !renew && !text.trim())}>
            {busy ? "处理中…" : deleting ? "确认删除" : renew ? "确认续期" : "保存记忆"}
          </button>
        </footer>
      </form>
    </dialog>
  );
}
