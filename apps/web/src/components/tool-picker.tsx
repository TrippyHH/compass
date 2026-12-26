import { useId, useRef, useState } from "react";
import type { components } from "@/generated/api";
import { useDocumentSession } from "./shell/session-boundary";
import "./tool-picker.css";

type Schema = components["schemas"];
type Selection = Schema["ToolSelection"];
type Pack = NonNullable<Selection["packs"]>[number];
type Item = { id: string; name: string; slots: number };
const packs: [Pack, string][] = [
  ["long_task", "长任务"],
  ["workflow_pack", "工作流编排"],
  ["semantic_govern", "指标口径治理"],
  ["python_sandbox", "Python 分析"],
];

function toggle<T>(items: T[], id: T) {
  return items.includes(id) ? items.filter((v) => v !== id) : [...items, id];
}

export function ToolPicker({
  scope,
  selection,
  disabled,
  capabilities,
  onChange,
}: {
  scope: { tenantId: string; workspaceId: string };
  selection?: Selection | null;
  disabled: boolean;
  capabilities: readonly string[];
  onChange: (selection?: Selection) => void;
}) {
  const api = useDocumentSession();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [workflows, setWorkflows] = useState<Item[]>([]);
  const [servers, setServers] = useState<Item[]>([]);
  const { packs: chosen = [], workflowIds = [], mcpServerIds = [] } = selection ?? {};
  const canGovern = capabilities.some((c) => c === "semantics.draft" || c === "semantics.govern");
  const visible = packs.filter(([key]) => key !== "semantic_govern" || canGovern);
  const count = chosen.length + workflowIds.length + mcpServerIds.length;
  // 一个外部连接会展开成多个工具，能力组只计入按钮数量，不挤占扩展名额。
  const slots =
    workflowIds.length +
    servers.filter((s) => mcpServerIds.includes(s.id)).reduce((n, s) => n + s.slots, 0);
  function change(next: Selection) {
    const value = { packs: chosen, workflowIds, mcpServerIds, ...next };
    onChange(
      value.packs.length + value.workflowIds.length + value.mcpServerIds.length ? value : undefined,
    );
  }
  async function load() {
    if (loading) return;
    setLoading(true);
    setFailed(false);
    const params = new URLSearchParams(scope);
    async function assets() {
      const rows: Item[] = [];
      const query = new URLSearchParams(scope);
      for (;;) {
        const page = await api.request<Schema["WorkflowAssetList"]>("analysis/workflows?" + query);
        for (const w of page.items)
          if (w.status === "active") rows.push({ id: w.assetId, name: w.name, slots: 1 });
        if (!page.nextCursor || rows.length >= 128) break;
        query.set("cursor", page.nextCursor);
      }
      setWorkflows(rows);
    }
    async function connections() {
      const response = await fetch("/api/mcp/connections?" + params, { cache: "no-store" });
      if (response.status === 403) {
        setServers([]);
        return;
      }
      if (!response.ok) throw Error();
      const data: Schema["McpConnectionList"] = await response.json();
      setServers(
        data.items
          .filter((c) => c.enabled)
          .map((c) => ({
            id: c.id,
            name: c.name,
            slots:
              c.selected_tools === "all"
                ? Math.max(1, c.tool_policies.length)
                : c.selected_tools.length,
          })),
      );
    }
    const results = await Promise.allSettled([assets(), connections()]);
    setFailed(results.some((r) => r.status === "rejected"));
    setLoading(false);
  }
  const groups = [
    ["workflowIds", "个人工作流", workflows, workflowIds],
    ["mcpServerIds", "外部连接", servers, mcpServerIds],
  ] as const;
  return (
    <div
      className="tool-picker"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (open && event.key === "Escape") {
          event.preventDefault();
          setOpen(false);
          trigger.current?.focus();
        }
      }}
    >
      <button
        type="button"
        ref={trigger}
        disabled={disabled}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          if (!open) void load();
          setOpen(!open);
        }}
      >
        工具与扩展{count ? " (" + count + ")" : ""}
      </button>
      {open && (
        <section className="tool-options" aria-label="选择工具与扩展" id={id}>
          <strong>能力组</strong>
          {visible.map(([key, name]) => (
            <label key={key}>
              <input
                type="checkbox"
                checked={chosen.includes(key)}
                onChange={() => change({ packs: toggle(chosen, key) })}
              />
              {name}
            </label>
          ))}
          {loading && <p role="status">正在加载个人扩展…</p>}
          {failed && (
            <p role="alert">
              部分扩展加载失败。
              <button type="button" onClick={() => void load()}>
                重试
              </button>
            </p>
          )}
          {groups.map(([key, title, items, ids]) => (
            <div key={key}>
              <strong>{title}</strong>
              {!loading && !items.length && <p>暂无已启用的{title}</p>}
              {items.map((item) => (
                <label key={item.id}>
                  <input
                    type="checkbox"
                    checked={ids.includes(item.id)}
                    disabled={!ids.includes(item.id) && (!item.slots || slots + item.slots > 12)}
                    onChange={() => change({ [key]: toggle(ids, item.id) })}
                  />
                  {item.name}
                  {key === "mcpServerIds" ? " · " + item.slots + " 个工具" : ""}
                </label>
              ))}
            </div>
          ))}
          {slots >= 12 && (
            <p role="status">单次最多手动装载 12 个扩展工具，请取消部分已选项后再选。</p>
          )}
        </section>
      )}
      {!open && count > 0 && (
        <div className="tool-chips">
          {visible
            .filter(([key]) => chosen.includes(key))
            .map(([key, name]) => (
              <button
                type="button"
                key={key}
                disabled={disabled}
                onClick={() => change({ packs: toggle(chosen, key) })}
              >
                <span className="sr-only">移除 </span>
                {name} ×
              </button>
            ))}
          {groups.flatMap(([key, title, items, ids]) =>
            ids.map((value) => (
              <button
                type="button"
                disabled={disabled}
                key={key + value}
                onClick={() => change({ [key]: toggle(ids, value) })}
              >
                <span className="sr-only">移除 </span>
                {items.find((s) => s.id === value)?.name ?? title} ×
              </button>
            )),
          )}
        </div>
      )}
    </div>
  );
}
