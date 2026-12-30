"use client";

import { useLayoutEffect, useEffect, useState, useRef, type ReactNode } from "react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type { PagePayload } from "@/contracts/page";
import "./gateway.css";

type Tool = {
  id: string;
  name: string;
  slug: string;
  remote: string;
  score: number;
  risk: string;
  description: string;
  state: string;
  hash: string;
  policy: Policy;
};
type Policy = { roles?: string[]; regions?: string[]; maxAmount?: number; readOnly?: boolean };
type Alert = {
  id: string;
  tool_id: string;
  slug: string;
  remote: string;
  before: unknown;
  after: unknown;
  hash: string;
  status: string;
};
type Entry = {
  id: string;
  createdAt: string;
  decision: string;
  name: string;
  source: string;
  traceId: string;
};
type Overview = {
  url: string;
  servers: { id: string; slug: string; state: string; scope: string; endpoint: string }[];
  tokens: { id: string; prefix: string; expiresAt: string; revokedAt?: string }[];
  tools: Tool[];
  alerts: Alert[];
  quality: {
    name: string;
    calls: number;
    p95: number;
    grade: string;
    success: string;
    invalid: string;
    errors: string;
  }[];
};
const tabs = ["出口与令牌", "服务目录", "检索试跑", "权限策略", "质量与生命周期"];
const states: Record<string, string[]> = {
  draft: ["staging", "retired"],
  staging: ["published", "draft", "retired"],
  published: ["deprecated", "quarantined"],
  deprecated: ["published", "retired", "quarantined"],
  degraded: ["published", "quarantined", "retired"],
  quarantined: ["retired"],
};
const labels: Record<string, string> = {
  draft: "草稿",
  staging: "预发布",
  published: "已发布",
  deprecated: "弃用",
  retired: "下线",
  quarantined: "隔离",
  degraded: "降级",
};
const split = (s: string) => s.split(/[,，\s]+/).filter(Boolean);

function Drawer({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const el = ref.current!,
      opener = document.activeElement;
    el.showModal();
    return () => {
      // 在卸载对话框之前关闭原生模态层，键盘焦点回到触发按钮。
      el.close();
      if (opener instanceof HTMLElement) opener.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      <header>
        <h2>{title}</h2>
        <button onClick={close}>关闭</button>
      </header>
      {children}
    </dialog>
  );
}

type Send = <T>(path: string, data: unknown, method?: string) => Promise<T>;
function Registration({ close, send, done }: { close: () => void; send: Send; done: () => void }) {
  const [step, go] = useState(0),
    [slug, setSlug] = useState(""),
    [endpoint, setEndpoint] = useState(""),
    [credential, key] = useState(""),
    [scope, setScope] = useState("workspace_shared");
  const [tools, choose] = useState<(Tool & { selected: boolean })[]>([]),
    [tags, tag] = useState(""),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const selected = tools.filter((t) => t.selected);
  const input = { slug, endpoint, scope, credential };
  const probe = async () => {
    wait(true);
    fail("");
    try {
      const result = await send<{ tools: Tool[] }>("servers/probe", input);
      choose(result.tools.map((t) => ({ ...t, risk: t.risk ?? "L3", selected: t.score >= 60 })));
      if (!result.tools.length) fail("未探测到工具，请检查服务配置。");
    } catch {
      fail(
        "无法完成 MCP 协议握手或端点未在允许白名单内：探测失败。请核对地址、凭据与白名单配置后重试。",
      );
    } finally {
      wait(false);
    }
  };
  const save = async () => {
    wait(true);
    try {
      await send("servers", {
        ...input,
        tools: selected.map((t) => ({ remote: t.remote, risk: t.risk, tags: split(tags) })),
      });
      done();
    } catch {
      fail("注册失败，请核对工具评分、地址和标识。");
    } finally {
      wait(false);
    }
  };
  return (
    <Drawer close={close} title="注册上游 MCP 服务">
      <h3>
        {step + 1} / 5　{["服务信息", "凭据托管", "握手与探测", "启用工具", "质量与指纹"][step]}
      </h3>
      {step === 0 && (
        <>
          <label>
            服务标识
            <input value={slug} onChange={(e) => setSlug(e.target.value)} placeholder="crm" />
          </label>
          <label>
            服务地址
            <input
              type="url"
              value={endpoint}
              onChange={(e) => setEndpoint(e.target.value)}
              placeholder="https://…/mcp"
            />
          </label>
          <label>
            共享范围
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="workspace_shared">工作区共享</option>
              <option value="tenant_shared">租户共享</option>
            </select>
          </label>
        </>
      )}
      {step === 1 && (
        <label>
          托管凭据（可选）
          <input
            autoComplete="off"
            type="password"
            value={credential}
            onChange={(e) => key(e.target.value)}
          />
        </label>
      )}
      {step === 2 && (
        <>
          <button onClick={probe} disabled={busy}>
            探测服务
          </button>
          {tools.map((t) => (
            <p key={t.remote}>
              {t.remote} · {t.description}
            </p>
          ))}
        </>
      )}
      {step === 3 && (
        <>
          <label>
            业务标签
            <input value={tags} onChange={(e) => tag(e.target.value)} placeholder="用逗号分隔" />
          </label>
          {tools.map((t) => (
            <article key={t.remote}>
              <label>
                <input
                  type="checkbox"
                  disabled={t.score < 60}
                  checked={t.selected}
                  onChange={() =>
                    choose((old) => old.map((v) => (v === t ? { ...t, selected: !t.selected } : v)))
                  }
                />
                {t.remote} · {t.score} 分
              </label>
              <label>
                风险等级
                <select
                  value={t.risk}
                  onChange={(e) =>
                    choose((old) => old.map((v) => (v === t ? { ...t, risk: e.target.value } : v)))
                  }
                >
                  {["L1", "L2", "L3", "L4"].map((r) => (
                    <option key={r}>{r}</option>
                  ))}
                </select>
              </label>
            </article>
          ))}
        </>
      )}
      {step === 4 && (
        <>
          <p>
            {slug} · {endpoint}
          </p>
          {selected.map((t) => (
            <article key={t.remote}>
              {t.remote} · {t.risk} · 静态评分 {t.score}
            </article>
          ))}
          <p>再次校验契约后保存为草稿，在质量页完成发布。</p>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      <footer>
        {step > 0 && (
          <button
            disabled={busy}
            onClick={() => {
              if (step <= 2) choose([]);
              go(step - 1);
              fail("");
            }}
          >
            上一步
          </button>
        )}
        {step < 4 ? (
          <button
            className="gw-primary"
            disabled={
              busy ||
              (!step && (!slug || !endpoint)) ||
              (step === 2 && !tools.length) ||
              (step === 3 && !selected.length)
            }
            onClick={() => go(step + 1)}
          >
            下一步
          </button>
        ) : (
          <button className="gw-primary" disabled={busy} onClick={save}>
            确认注册并锁定指纹
          </button>
        )}
      </footer>
    </Drawer>
  );
}

function PolicyForm({ tool, save }: { tool: Tool; save: (rule: Policy) => void }) {
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const roles = split(String(f.get("roles"))),
          regions = split(String(f.get("regions")));
        save({
          ...(roles.length ? { roles } : {}),
          ...(regions.length ? { regions } : {}),
          maxAmount: Number(f.get("amount")),
          readOnly: f.has("readOnly"),
        });
      }}
    >
      <p>
        {tool.name} · {tool.risk}
      </p>
      <label>
        允许角色
        <input
          name="roles"
          defaultValue={tool.policy.roles?.join(",")}
          placeholder="留空沿用默认角色"
        />
      </label>
      <label>
        允许大区
        <input
          name="regions"
          defaultValue={tool.policy.regions?.join(",")}
          placeholder="east,north"
        />
      </label>
      <label>
        金额上限
        <input
          required
          type="number"
          name="amount"
          min={0}
          max={50000}
          defaultValue={tool.policy.maxAmount ?? 50000}
        />
      </label>
      <label>
        <input type="checkbox" name="readOnly" defaultChecked={tool.policy.readOnly} />
        只读
      </label>
      <button className="gw-primary">保存策略</button>
    </form>
  );
}

export function GatewayPage({ payload }: { payload: PagePayload }) {
  const api = useDocumentSession(),
    id = payload.page.id;
  const admin =
    payload.session.isPlatformAdmin || payload.session.tenantCapabilities.includes("members.write");
  const audit = id === "security-audit",
    alerts = id === "security-alerts";
  const { tenantId, workspaceId } = payload.session.scope;
  const [tab, setTab] = useState(id === "security-policies" ? 3 : 0),
    [refresh, reload] = useState(0),
    [period, range] = useState("24h");
  const [info, setInfo] = useState<Overview>(),
    [warnings, warn] = useState<Alert[]>([]),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const [show, dialog] = useState(""),
    [secret, key] = useState(""),
    [role, setRole] = useState("analyst"),
    [query, search] = useState(""),
    [ttl, hours] = useState(24);
  const [matches, results] = useState<{ items: Tool[]; excluded?: number }>(),
    [selected, pick] = useState<Tool>(),
    [review, inspect] = useState<Alert>(),
    [reason, explain] = useState(""),
    [confirm, ack] = useState(false);
  const [detail, view] = useState<unknown>(),
    [transition, change] = useState(""),
    [replacement, replace] = useState("");
  const [filter, edit] = useState({
    workspaceId: workspaceId ?? "",
    source: "",
    decision: "",
    name: "",
    actor: "",
    traceId: "",
    from: "",
    to: "",
    hash: "",
  });
  const [filters, apply] = useState(filter),
    [page, jump] = useState(1),
    [log, record] = useState<{ items: Entry[]; total: number }>();
  const base = new URLSearchParams({
    tenantId: tenantId ?? "",
    workspaceId: workspaceId ?? "",
  }).toString();
  const auditQuery = new URLSearchParams({
    ...filters,
    tenantId: tenantId ?? "",
    page: String(page),
  }).toString();
  const path = audit
    ? "audit?" + auditQuery
    : alerts
      ? "alerts?" + base
      : "overview?" + base + "&period=" + period;
  useEffect(() => {
    const controller = new AbortController();
    api
      .request<Overview & { items: Alert[] & Entry[]; total: number }>(
        "mcp-gateway/" + path,
        "GET",
        undefined,
        { signal: controller.signal },
      )
      .then((data) => {
        if (audit) record(data);
        else if (alerts) warn(data.items);
        else {
          setInfo(data);
          warn(data.alerts);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) fail("网关数据暂不可用，请检查服务配置。");
      });
    return () => controller.abort();
  }, [api, path, audit, alerts, refresh]);
  const send: Send = (url, data, method = "POST") =>
    api.request("mcp-gateway/" + url + "?" + base, method, data);
  const close = () => {
    dialog("");
    key("");
    explain("");
    ack(false);
    replace("");
  };
  const done = () => {
    close();
    reload((n) => n + 1);
  };
  const run = async (fn: () => Promise<void>) => {
    wait(true);
    fail("");
    try {
      await fn();
    } catch {
      fail("操作未完成。请检查权限、参数、依赖和工具当前状态。");
    } finally {
      wait(false);
    }
  };
  const issue = (path: string) =>
    run(async () => {
      const data = await send<{ token?: string }>(path, {
        roles: [role],
        ttlSeconds: Math.round(ttl * 3600),
      });
      if (data.token) {
        key(data.token);
        dialog("令牌已签发");
      }
      reload((n) => n + 1);
    });
  const roleSelect = (
    <label>
      {tab === 2 ? "模拟角色" : "令牌角色"}
      <select value={role} onChange={(e) => setRole(e.target.value)}>
        {["analyst", "viewer", "ops_manager", "admin", "auditor"].map((k) => (
          <option key={k}>{k}</option>
        ))}
      </select>
    </label>
  );
  const notice = error && (
    <p role="alert">
      {error}{" "}
      <button
        onClick={() => {
          fail("");
          reload((n) => n + 1);
        }}
      >
        重试
      </button>
    </p>
  );
  const alertList = warnings.map((a) => (
    <article key={a.id}>
      <p>
        {a.status === "open"
          ? "安全熔断：网关纳管服务「" +
            a.slug +
            "」的工具「" +
            a.remote +
            "」契约指纹发生未授权变更，已自动切入隔离态并阻断调用，待管理员复审。"
          : "已处理 · " + a.remote}
      </p>
      {admin && a.status === "open" && (
        <button
          onClick={() => {
            inspect(a);
            dialog("契约复审");
          }}
        >
          复审指纹
        </button>
      )}
    </article>
  ));
  return (
    <section className="gw" aria-label="MCP 工具网关">
      <header>
        <h2>{audit ? "网关调用审计" : alerts ? "健康与预警" : "MCP 工具网关"}</h2>
        <span>{payload.session.workspace?.name}</span>
      </header>
      {!show && notice}
      {alerts ? (
        alertList.length ? (
          alertList
        ) : (
          <p>暂无网关预警。</p>
        )
      ) : audit ? (
        <>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              apply({ ...filter });
              jump(1);
              record(undefined);
              reload((n) => n + 1);
            }}
          >
            <div className="gw-grid">
              {(["source", "decision"] as const).map((k) => (
                <label key={k}>
                  {k === "source" ? "来源" : "裁决"}
                  <select
                    value={filter[k]}
                    onChange={(e) => edit({ ...filter, [k]: e.target.value })}
                  >
                    <option value="">全部</option>
                    {(k === "source"
                      ? ["external", "compass", "mcp_app", "scheduler", "subagent", "console"]
                      : [
                          "allowed",
                          "denied_abac",
                          "denied_rbac",
                          "denied_lifecycle",
                          "invalid_parameters",
                          "hitl_pending",
                          "hitl_approved",
                          "hitl_rejected",
                          "quarantined_drift",
                          "upstream_error",
                        ]
                    ).map((x) => (
                      <option key={x}>{x}</option>
                    ))}
                  </select>
                </label>
              ))}
              {Object.entries({
                workspaceId: "工作区",
                actor: "调用主体",
                name: "工具名",
                traceId: "Trace ID",
                hash: "版本指纹",
                from: "开始于",
                to: "截止于",
              }).map(([k, title]) => (
                <label key={k}>
                  {title}
                  <input
                    type={k === "from" || k === "to" ? "datetime-local" : "text"}
                    value={filter[k as keyof typeof filter]}
                    onChange={(e) => edit({ ...filter, [k]: e.target.value })}
                  />
                </label>
              ))}
            </div>
            <footer>
              <button className="gw-primary">筛选网关</button>
              {payload.pageData.canExportGatewayAudit && (
                <button
                  disabled={busy}
                  type="button"
                  onClick={() =>
                    run(async () => {
                      const { workspaceId, ...input } = filters;
                      const blob = await api.request<Blob>(
                        "mcp-gateway/audit/export?" +
                          new URLSearchParams({ tenantId: tenantId ?? "", workspaceId }),
                        "POST",
                        input,
                      );
                      api.download(blob, "gateway.csv");
                    })
                  }
                >
                  导出网关 CSV
                </button>
              )}
            </footer>
          </form>
          {log && !log.items.length && <p>当前筛选条件下暂无匹配的网关工具调用审计记录。</p>}
          {log?.items.map((row) => (
            <article key={row.id}>
              <strong>{row.name}</strong>
              <p>
                {row.createdAt} · {row.source} · {row.decision}
              </p>
              <button
                onClick={() => {
                  view(row);
                  dialog("调用证据链");
                }}
              >
                证据链
              </button>
            </article>
          ))}
          {log && log.total > 50 && (
            <footer>
              <button disabled={page === 1} onClick={() => jump(page - 1)}>
                上一页
              </button>
              {page}
              <button disabled={page * 50 >= log.total} onClick={() => jump(page + 1)}>
                下一页
              </button>
            </footer>
          )}
        </>
      ) : (
        <>
          <nav>
            {tabs.map((name, i) => (
              <button key={name} aria-pressed={tab === i} onClick={() => setTab(i)}>
                {name}
              </button>
            ))}
          </nav>
          {tab === 0 && info && (
            <>
              <h3>统一 MCP 接入地址</h3>
              <code>{info.url}</code>
              <button
                onClick={() =>
                  run(async () =>
                    navigator.clipboard.writeText(
                      JSON.stringify(
                        {
                          mcpServers: {
                            compass: {
                              type: "http",
                              url: info.url,
                              headers: { Authorization: "Bearer <网关令牌>" },
                            },
                          },
                        },
                        null,
                        2,
                      ),
                    ),
                  )
                }
              >
                复制挂载 JSON
              </button>
              <div className="gw-grid">
                {roleSelect}
                <label>
                  有效期（小时）
                  <input
                    type="number"
                    min={1}
                    max={720}
                    value={ttl}
                    onChange={(e) => hours(Number(e.target.value))}
                  />
                </label>
              </div>
              <button
                className="gw-primary"
                disabled={busy || ttl < 1 || ttl > 720}
                onClick={() => issue("tokens")}
              >
                签发访问令牌
              </button>
              {info.tokens.map((t) => (
                <article key={t.id}>
                  {t.prefix}… · {t.expiresAt}{" "}
                  {t.revokedAt ? (
                    "已吊销"
                  ) : (
                    <>
                      <button disabled={busy} onClick={() => issue("tokens/" + t.id + "/rotate")}>
                        轮换
                      </button>
                      <button disabled={busy} onClick={() => issue("tokens/" + t.id + "/revoke")}>
                        吊销
                      </button>
                    </>
                  )}
                </article>
              ))}
            </>
          )}
          {tab === 1 && (
            <>
              <button className="gw-primary" onClick={() => dialog("注册")}>
                ＋ 注册上游 MCP 服务
              </button>
              {info?.servers.map((s) => (
                <article key={s.id}>
                  <h3>{s.slug}</h3>
                  <p>
                    {s.endpoint} · {s.scope} · {labels[s.state]}
                  </p>
                  {info.tools
                    .filter((t) => t.slug === s.slug)
                    .map((t) => (
                      <p key={t.id}>
                        {t.remote} · {t.risk} · {labels[t.state]}
                      </p>
                    ))}
                </article>
              ))}
            </>
          )}
          {tab === 2 && (
            <>
              <div className="gw-grid">
                {roleSelect}
                <label>
                  业务意图
                  <input value={query} onChange={(e) => search(e.target.value)} />
                </label>
              </div>
              <button
                className="gw-primary"
                disabled={busy}
                onClick={() =>
                  run(async () => results(await send("search/dry-run", { query, role, topK: 5 })))
                }
              >
                试跑
              </button>
              {matches && (
                <p>
                  命中 {matches.items.length} 项。权限或发布状态排除 {matches.excluded ?? 0} 项。
                </p>
              )}
              {matches?.items.map((t) => (
                <article key={t.name}>
                  {t.name} · {t.score} 分<p>{t.description}</p>
                </article>
              ))}
            </>
          )}
          {tab === 4 && (
            <>
              <label>
                统计范围
                <select value={period} onChange={(e) => range(e.target.value)}>
                  <option value="24h">24 小时</option>
                  <option value="7d">7 天</option>
                </select>
              </label>
              {alertList}
            </>
          )}
          {tab >= 3 &&
            info?.tools.map((t) => {
              const row = info.quality.find((q) => q.name === t.name);
              return (
                <article key={t.id}>
                  <h3>
                    {t.remote} · {t.risk}
                  </h3>
                  <p>
                    {t.description} · {labels[t.state]}
                  </p>
                  {tab === 3 ? (
                    <>
                      <p>
                        允许角色 {t.policy.roles?.join("、") ?? "默认"} · 大区{" "}
                        {t.policy.regions?.join("、") ?? "默认"}
                      </p>
                      <button
                        onClick={() => {
                          pick(t);
                          dialog("权限策略");
                        }}
                      >
                        修改策略
                      </button>
                    </>
                  ) : (
                    <>
                      <p>
                        静态评分 {t.score} · {row?.grade} · 调用 {row?.calls ?? 0} · 成功{" "}
                        {row?.success ?? "—"}% · P95 {Math.round(row?.p95 ?? 0)} ms · 参数失败{" "}
                        {row?.invalid ?? "—"}% · 故障 {row?.errors ?? "—"}%
                      </p>
                      <button
                        onClick={() =>
                          run(async () => {
                            view(
                              await api.request("mcp-gateway/tools/" + t.id + "/versions?" + base),
                            );
                            dialog("版本记录");
                          })
                        }
                      >
                        版本记录
                      </button>
                      {states[t.state]?.map((next) => (
                        <button
                          key={next}
                          onClick={() => {
                            pick(t);
                            change(next);
                            dialog("变更生命周期");
                          }}
                        >
                          {labels[next]}
                        </button>
                      ))}
                    </>
                  )}
                </article>
              );
            })}
        </>
      )}
      {show === "注册" ? (
        <Registration close={close} send={send} done={done} />
      ) : (
        show && (
          <Drawer title={show} close={close}>
            {notice}
            {show === "令牌已签发" ? (
              <>
                <p>
                  请立即复制并妥善保存此网关访问令牌。关闭窗口后系统仅保留掩码前缀，不再显示完整密钥。
                </p>
                <code>{secret}</code>
                <button onClick={() => run(() => navigator.clipboard.writeText(secret))}>
                  复制令牌
                </button>
              </>
            ) : show === "权限策略" && selected ? (
              <PolicyForm
                tool={selected}
                save={(policy) =>
                  run(async () => {
                    await send("policies", { toolId: selected.id, policy }, "PUT");
                    done();
                  })
                }
              />
            ) : show === "变更生命周期" || show === "契约复审" ? (
              <>
                {show === "契约复审" && review ? (
                  <>
                    <h3>原契约</h3>
                    <pre>{JSON.stringify(review.before, null, 2)}</pre>
                    <h3>当前契约</h3>
                    <pre>{JSON.stringify(review.after, null, 2)}</pre>
                  </>
                ) : (
                  <>
                    <p>
                      {selected?.name} → {labels[transition]}
                    </p>
                    <label>
                      替代工具
                      <input value={replacement} onChange={(e) => replace(e.target.value)} />
                    </label>
                    <label>
                      <input
                        type="checkbox"
                        checked={confirm}
                        onChange={(e) => ack(e.target.checked)}
                      />
                      已核对在途审批，确认阻断依赖
                    </label>
                  </>
                )}
                <label>
                  变更原因
                  <input value={reason} onChange={(e) => explain(e.target.value)} />
                </label>
                <button
                  disabled={!reason.trim() || busy}
                  className="gw-primary"
                  onClick={() =>
                    run(async () => {
                      if (show === "契约复审" && review)
                        await send("tools/" + review.tool_id + "/resign-schema", {
                          hash: review.hash,
                          reason,
                        });
                      else if (selected)
                        await send("tools/" + selected.id + "/lifecycle", {
                          state: transition,
                          reason,
                          confirm,
                          replacement,
                        });
                      done();
                    })
                  }
                >
                  {show === "契约复审" ? "重签并恢复" : "确认变更"}
                </button>
              </>
            ) : (
              <pre>{JSON.stringify(detail, null, 2)}</pre>
            )}
          </Drawer>
        )
      )}
    </section>
  );
}
