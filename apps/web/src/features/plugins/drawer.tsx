import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import type { Connection, Item, Check, Submit } from "./page";
export type Panel = {
  kind: "connection" | "preview" | "trial" | "delete" | "review" | "check" | "draft";
  item?: Item;
  connection?: Connection;
  action?: string;
};
export function Report({ check }: { check: Check }) {
  return (
    <div className="pm-report" data-pass={check.passed}>
      {check.probeStatus === "auth_probe_skipped" ? (
        "未提供临时凭据，个人接入时须完成实测。"
      ) : check.passed ? (
        <>
          连通与机审质检通过，共发现 {check.tools?.length ?? 0} 个可用工具（耗时 {check.elapsedMs}{" "}
          ms）。
        </>
      ) : (
        <>未通过连接与自动化机审质检：{check.errors?.join("、")}。请修正后重试。</>
      )}
      {check.warnings?.map((w) => (
        <p key={w}>{w}</p>
      ))}
    </div>
  );
}
export function Mode({
  mode,
  disabled,
  onChange,
}: {
  mode: string;
  disabled?: boolean;
  onChange: (s: string) => void;
}) {
  return (
    <select
      aria-label="加载模式"
      disabled={disabled}
      value={mode}
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="deferred">按需加载</option>
      <option value="always_load">始终加载</option>
      <option value="auto">自动判断</option>
    </select>
  );
}
const actions: Record<string, string> = {
  approve: "批准",
  reject: "驳回",
  disable: "一键下架",
  restore: "恢复上架",
};
export function Drawer({
  panel,
  connections,
  submit,
  close,
  busy,
  error,
  report,
}: {
  panel: Panel;
  connections: Connection[];
  submit: Submit;
  close: () => void;
  busy: boolean;
  error: string;
  report?: Check;
}) {
  const { kind, item, connection: c, action } = panel;
  const dialog = useRef<HTMLDialogElement>(null);
  const [auth, setAuth] = useState<string>(c?.authType ?? item?.authType ?? "none");
  const [mode, setMode] = useState<string>(c?.loadingMode ?? "deferred");
  const [query, setQuery] = useState("");
  const draft = kind === "draft";
  const connection = kind === "connection";
  const fixed = connection && Boolean(item || c?.catalogItemId);
  const tools = report?.tools ?? c?.lastCheck?.tools ?? item?.discoveredTools ?? [];
  const check = report ?? item?.lastCheck ?? c?.lastCheck;
  const title =
    kind === "trial"
      ? "检索试测"
      : kind === "preview"
        ? item?.name
        : kind === "review"
          ? actions[action!]
          : kind === "delete"
            ? "删除连接"
            : kind === "check"
              ? "运行准入质检"
              : draft
                ? item
                  ? "编辑草稿"
                  : "提交插件上架"
                : c
                  ? "编辑连接"
                  : item
                    ? "接入插件"
                    : "自定义 MCP 接入";
  useEffect(() => {
    const el = dialog.current!;
    // 原生模态框限制 Tab 范围，卸载时把焦点交还给触发操作的按钮。
    const opener = document.activeElement;
    el.showModal();
    return () => {
      el.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);
  const trial = connections
    .filter((v) => v.enabled && v.available && v.loadingMode !== "always_load")
    .flatMap((v) =>
      (v.lastCheck?.tools ?? [])
        .filter((t) => v.selectedTools === "all" || v.selectedTools.includes(t.name))
        .map((t) => ({ ...t, server: v.name })),
    )
    .filter((t) => {
      const text = query.trim().toLowerCase();
      const label = t.server + "/" + t.name;
      if (text.startsWith("select:"))
        return text
          .slice(7)
          .split(",")
          .some((n) => [label, t.name].some((s) => s.toLowerCase() === n.trim()));
      return text
        .split(/\s+/)
        .every((term) => (label + t.description).toLowerCase().includes(term));
    });
  function save(form: HTMLFormElement, probe: boolean) {
    const data = new FormData(form);
    const val = (key: string) => String(data.get(key) ?? "").trim();
    const token = val("token");
    const secret = token && auth === "bearer" ? { token } : {};
    const revision = item?.revision;
    const path = "catalog/" + item?.id;
    if (kind === "delete" && c)
      return submit("connections/" + c.id, "DELETE", { revision: c.revision });
    if (kind === "review")
      return submit(path + (action === "disable" ? "/disable" : "/review"), "POST", {
        revision,
        action,
        comment: val("comment") || null,
      });
    if (kind === "check") return submit(path + "/check", "POST", { revision, ...secret });
    const endpoint = fixed ? (c?.endpoint ?? item?.endpoint) : val("endpoint");
    const core = { endpoint, authType: auth };
    if (probe) {
      const saved = c && !token && c.endpoint === endpoint && c.authType === auth;
      return submit(
        "connections/probe",
        "POST",
        saved ? { connectionId: c.id } : { ...core, ...secret },
      );
    }
    const name = val("name");
    if (draft)
      return submit(item ? path : "catalog", item ? "PATCH" : "POST", {
        ...core,
        name,
        revision: revision ?? 0,
        slug: val("slug"),
        summary: val("summary"),
        visibility: val("visibility"),
        ...(c ? { connectionId: c.id } : {}),
      });
    // 只提交勾选的远端短名。未知工具默认要求人工审批。
    const selected = tools.filter((t) => data.has("select-" + t.name));
    const policies = selected.map((t) => {
      const choice = val("policy-" + t.name);
      return {
        name: t.name,
        effect: choice === "auto" ? "read_only" : choice || "unknown",
        approval: choice === "auto" ? "none" : "required",
      };
    });
    return submit(c ? "connections/" + c.id : "connections", c ? "PATCH" : "POST", {
      ...core,
      ...secret,
      name,
      revision: c?.revision ?? 0,
      loadingMode: mode,
      enabled: data.has("enabled"),
      required: data.has("required"),
      maxInflight: Number(val("limit")),
      ...(item && !c ? { catalogItemId: item.id } : {}),
      ...(tools.length
        ? { selectedTools: selected.map((t) => t.name), toolPolicies: policies }
        : {}),
    });
  }
  return (
    <dialog
      ref={dialog}
      aria-labelledby="pm-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) close();
      }}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save(e.currentTarget, false);
        }}
      >
        <header>
          <h2 id="pm-title">{title}</h2>
          <button aria-label="关闭" type="button" disabled={busy} onClick={close}>
            <X size={16} />
          </button>
        </header>
        {kind === "trial" && (
          <>
            <p>
              在已启用的工具中预览关键词或 select: 服务名/工具名。实际排序与可用预算由运行时确定。
            </p>
            <label>
              检索词
              <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
            {!trial.length && <p>没有匹配的工具。请更换关键词，或使用 select: 工具短名。</p>}
            {trial.map((t) => (
              <div key={t.server + t.name}>
                <strong>
                  {t.server}/{t.name}
                </strong>
                <p>{t.description}</p>
              </div>
            ))}
          </>
        )}
        {kind === "delete" && <p>确认删除「{c?.name}」及其个人凭据？</p>}
        {kind === "preview" && <p>{item?.summary}</p>}
        {kind === "review" && (
          <>
            <p>
              {action === "disable"
                ? "下架「" +
                  item?.name +
                  "」后，市场将停止展示且禁止新接入；已接入该条目的个人连接将在下次分析任务中自动停用。"
                : item?.name + " · " + item?.summary}
            </p>
            <p>{item?.endpoint}</p>
            <label>
              审核意见
              <textarea name="comment" maxLength={500} />
            </label>
          </>
        )}
        {(connection || draft) && (
          <>
            <label>
              插件名称
              <input name="name" defaultValue={c?.name ?? item?.name} required maxLength={80} />
            </label>
            {draft && (
              <>
                <label>
                  市场标识
                  <input
                    name="slug"
                    required
                    pattern="[a-z][a-z0-9_]{2,39}"
                    defaultValue={
                      item?.slug ?? (c ? "mcp_" + c.id.replaceAll("-", "").slice(0, 12) : "")
                    }
                    placeholder="如 retail_schedule"
                  />
                </label>
                <label>
                  插件简介
                  <textarea
                    name="summary"
                    minLength={4}
                    maxLength={300}
                    required
                    defaultValue={item?.summary ?? (c ? "远程工具 · " + c.name : "")}
                  />
                </label>
                <label>
                  可见范围
                  <select name="visibility" defaultValue={item?.visibility ?? "tenant_private"}>
                    <option value="tenant_private">租户私有</option>
                    <option value="platform_public">平台公共</option>
                  </select>
                </label>
              </>
            )}
            <label>
              Endpoint
              <input
                name="endpoint"
                type="url"
                required
                placeholder="https://example.com/mcp"
                readOnly={fixed}
                defaultValue={c?.endpoint ?? item?.endpoint}
              />
            </label>
            <label>
              认证方式
              <select disabled={fixed} value={auth} onChange={(e) => setAuth(e.target.value)}>
                <option value="none">免认证</option>
                <option value="bearer">Bearer Token</option>
              </select>
            </label>
          </>
        )}
        {auth === "bearer" && (kind === "check" || connection) && (
          <label>
            {connection ? "个人 Token" : "临时测试 Token（可选）"}
            <input
              type="password"
              name="token"
              autoComplete="new-password"
              placeholder={
                connection && c?.hasToken ? "已加密保存，留空保持当前凭据不变" : "仅用于本次认证"
              }
            />
          </label>
        )}
        {connection && (
          <>
            <label>
              加载模式
              <Mode mode={mode} onChange={setMode} />
            </label>
            <label>
              并发上限
              <select name="limit" defaultValue={c?.maxInflight ?? 1}>
                <option>1</option>
                <option>2</option>
              </select>
            </label>
            <label>
              <input type="checkbox" name="enabled" defaultChecked={c?.enabled ?? true} />
              质检通过后启用
            </label>
            <label>
              <input type="checkbox" name="required" defaultChecked={c?.required} />
              连接不可用时中止分析
            </label>
            <button
              type="button"
              disabled={busy}
              onClick={(e) => save(e.currentTarget.form!, true)}
            >
              测试连通并质检
            </button>
          </>
        )}
        {check && <Report check={check} />}
        {(connection || kind === "preview" || kind === "review") && (
          <>
            <h3>可用工具 · {tools.length}</h3>
            {tools.map((t) => {
              const policy = c?.toolPolicies.find((v) => v.name === t.name);
              return (
                <section className="pm-tool" key={t.name}>
                  <label>
                    {connection && (
                      <input
                        type="checkbox"
                        name={"select-" + t.name}
                        defaultChecked={
                          !c || c.selectedTools === "all" || c.selectedTools.includes(t.name)
                        }
                      />
                    )}
                    {t.name}
                  </label>
                  <p>{t.description}</p>
                  {connection && (
                    <select
                      name={"policy-" + t.name}
                      aria-label={t.name + " 执行策略"}
                      defaultValue={
                        policy?.approval === "none" ? "auto" : (policy?.effect ?? "unknown")
                      }
                    >
                      <option value="unknown">未知 · 需要审批</option>
                      <option value="read_only">只读 · 需要审批</option>
                      <option value="external_write">外部写入 · 需要审批</option>
                      <option value="local_artifact">生成文件 · 需要审批</option>
                      <option value="auto">已确认只读 · 自动执行</option>
                    </select>
                  )}
                </section>
              );
            })}
          </>
        )}
        {error && <p role="alert">{error}</p>}
        {kind !== "preview" && kind !== "trial" && (
          <footer>
            <button type="button" disabled={busy} onClick={close}>
              取消
            </button>
            <button className="pm-primary" disabled={busy} type="submit">
              {busy
                ? "处理中…"
                : connection
                  ? "保存接入"
                  : draft
                    ? "保存草稿"
                    : kind === "delete"
                      ? "确认删除"
                      : title}
            </button>
          </footer>
        )}
      </form>
    </dialog>
  );
}
