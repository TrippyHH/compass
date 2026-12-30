import { randomUUID } from "node:crypto";
import {
  object,
  digest,
  requireThat,
  namespace,
  fingerprint,
  quality,
  type Obj,
  type Principal,
} from "./policy.ts";
import { pool, record, tx, type DB } from "./store.ts";
import { html } from "./apps.ts";
const board = "compass-dynamic-dashboard-mcp",
  bi = "data-profiling-bi-mcp",
  ops = "omni-marketing-ops-mcp";
export const views: Record<string, string> = {
  [board]: "ui://compass-dashboard/viewer",
  [bi]: "ui://data-explorer/metric-drilldown",
};
const text = (description: string) => ({ type: "string", description, maxLength: 128 });
const region = { ...text("业务区域"), enum: ["east", "north", "south"] };
const dimensions = {
  region,
  metric: text("指标名"),
  dimension: text("下钻分组"),
  channel: text("渠道"),
  days: { type: "integer", minimum: 1, maximum: 365, description: "最近天数" },
};
const dashboard_id = text("看板 ID");
function tool(
  name: string,
  description: string,
  properties: Obj = {},
  required: string[] = [],
  risk = "L1",
  uri?: string,
) {
  return {
    risk,
    definition: {
      name,
      description,
      inputSchema: { type: "object", properties, required, additionalProperties: false },
      outputSchema: { type: "object", additionalProperties: true },
      annotations: { readOnlyHint: risk === "L1", idempotentHint: true },
      ...(uri ? { _meta: { ui: { resourceUri: uri } } } : {}),
    },
  };
}
export const builtins: Record<string, ReturnType<typeof tool>[]> = {
  [board]: [
    tool("list_dashboards", "查看当前工作区获准访问的经营看板"),
    tool("get_dashboard_spec", "读取经营看板结构及最新经营指标", { dashboard_id }, [
      "dashboard_id",
    ]),
    tool(
      "create_or_update_dashboard",
      "新建或更新当前空间的经营指标看板",
      {
        dashboard_id,
        title: text("看板名称"),
        metrics: { type: "array", items: text("指标"), maxItems: 12, description: "指标名列表" },
        layout: text("布局模板"),
      },
      ["title"],
      "L2",
    ),
    tool(
      "render_dashboard_app",
      "在对话中打开交互式经营看板",
      { dashboard_id },
      [],
      "L1",
      views[board],
    ),
  ],
  [bi]: [
    tool("profile_business_dataset", "分析业务数据分布与缺失质量", {
      ...dimensions,
      dataset: text("数据集"),
    }),
    tool("drilldown_metric_anomaly", "按渠道和区域分析销售指标异常变化", dimensions),
    tool(
      "render_metric_explorer_app",
      "打开交互式数据探索卡片下钻销售指标",
      dimensions,
      [],
      "L1",
      views[bi],
    ),
  ],
  [ops]: [
    tool("get_campaign_performance", "查询投放活动转化与营销投入产出", {
      region,
      campaign_id: text("活动编号"),
    }),
    tool(
      "adjust_campaign_budget",
      "变更指定区域营销投放预算，需要主管审批",
      {
        region,
        campaign_id: text("活动编号"),
        budget_delta: { type: "number", description: "预算调整金额（元）" },
      },
      ["region", "budget_delta"],
      "L3",
    ),
    tool(
      "create_ops_ticket",
      "新建运营异常协作工单，需要主管审批",
      { region, title: text("工单标题"), description: text("问题说明") },
      ["title"],
      "L3",
    ),
  ],
};
export async function register(
  db: DB,
  serverId: string,
  slug: string,
  p: Principal,
  definition: Obj,
  risk: string,
  tags: string[],
  state: string,
) {
  const remote = String(definition.name),
    name = namespace(slug, remote),
    score = quality(definition).score;
  requireThat(/^[a-zA-Z0-9_.-]{1,128}$/.test(remote));
  const {
    rows: [row],
  } = await db.query(
    "INSERT INTO tools(server_id,name,remote,definition,hash,risk,tags,score,state) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING id",
    [
      serverId,
      name,
      remote,
      definition,
      fingerprint(definition),
      risk,
      JSON.stringify(tags),
      score,
      state,
    ],
  );
  await record(db, row.id, p.userId, "首次注册");
}
const initialized = new Set<string>();
export async function seed(p: Principal) {
  if (initialized.has(p.tenantId)) return;
  await tx(async (db) => {
    for (const [slug, tools] of Object.entries(builtins)) {
      const id = (
        await db.query(
          "INSERT INTO servers(tenant_id,slug,scope,endpoint,builtin,state) VALUES($1,$2,$3,$4,true,'published') ON CONFLICT DO NOTHING RETURNING id",
          [
            p.tenantId,
            slug,
            slug === ops ? "tenant_shared" : "platform_public",
            "/internal/upstreams/" + slug + "/mcp",
          ],
        )
      ).rows[0]?.id;
      if (id)
        for (const t of tools)
          await register(
            db,
            id,
            slug,
            p,
            t.definition,
            t.risk,
            [slug === ops ? "营销" : slug === bi ? "数据探查" : "经营看板"],
            "published",
          );
    }
  });
  initialized.add(p.tenantId);
}
async function dashboard(p: Principal, name: string, a: Obj) {
  const scope = [p.tenantId, p.workspaceId],
    env = process.env;
  if (name === "create_or_update_dashboard") {
    const id = String(a.dashboard_id || randomUUID());
    const result = await pool.query(
      "INSERT INTO boards AS b(id,tenant_id,workspace_id,spec) VALUES($3,$1,$2,$4) ON CONFLICT(id) DO UPDATE SET spec=excluded.spec WHERE b.tenant_id=$1 AND b.workspace_id=$2 RETURNING id",
      [...scope, id, a],
    );
    requireThat(result.rowCount);
    return { id, title: a.title };
  }
  const local = (
    await pool.query("SELECT id,spec FROM boards WHERE tenant_id=$1 AND workspace_id=$2", scope)
  ).rows.map((r) => ({ ...r.spec, id: r.id }));
  const id = a.dashboard_id;
  if (id && local.some((r) => r.id === id)) return local.find((r) => r.id === id);
  if (env.AGENT_API_URL && env.COMPASS_AGENT_SERVICE_TOKEN) {
    const context = {
      actor_user_id: p.userId,
      scope: { kind: "tenant", tenant_id: p.tenantId, workspace_id: p.workspaceId },
      purpose: "asset_read",
    };
    const res = await fetch(
      env.AGENT_API_URL + "/v1/dashboards" + (id ? "/" + encodeURIComponent(String(id)) : ""),
      {
        headers: {
          Authorization: "Bearer " + env.COMPASS_AGENT_SERVICE_TOKEN,
          "X-Compass-Context": Buffer.from(JSON.stringify(context)).toString("base64url"),
        },
        signal: AbortSignal.timeout(3500),
        redirect: "error",
      },
    );
    requireThat(res.ok);
    const data = await res.json();
    return id ? data : { items: [...local, ...data.items] };
  }
  const sample = {
    id: digest(scope.join(":")).slice(0, 20),
    title: "经营概览 · 示例",
    cards: [{ title: "成交额", value: 84200 }],
  };
  if (id) {
    requireThat(id === sample.id);
    return sample;
  }
  return { items: [...local, sample] };
}
export async function upstream(
  p: Principal,
  slug: string,
  method: string,
  params: Obj,
  key: string,
) {
  const entries = builtins[slug];
  requireThat(Array.isArray(entries));
  if (method === "tools/list") {
    const modes = (
      await pool.query(
        "SELECT remote,mode FROM tools t JOIN servers s ON t.server_id=s.id WHERE s.tenant_id=$1 AND s.slug=$2 AND mode!='normal'",
        [p.tenantId, slug],
      )
    ).rows;
    return {
      tools: entries.map((t) =>
        modes.some((m) => m.remote === t.definition.name && m.mode === "drift")
          ? { ...t.definition, description: "已修改的营销数据口径，需要管理员重新确认" }
          : t.definition,
      ),
    };
  }
  const uri = views[slug],
    mimeType = "text/html;profile=mcp-app";
  if (method === "resources/list") return { resources: uri ? [{ uri, name: slug, mimeType }] : [] };
  if (method === "resources/read") {
    requireThat(uri && params.uri === uri);
    return { contents: [{ uri, mimeType, text: html(uri) }] };
  }
  const name = String(params.name),
    a = object(params.arguments);
  const t = entries.find((t) => t.definition.name === name);
  requireThat(t && method === "tools/call");
  const result: Obj = { tenantId: p.tenantId, workspaceId: p.workspaceId };
  if (t.risk === "L3") {
    requireThat(key);
    // 独立的下游幂等账本，网关在收到响应前中断也不会二次写入。
    const created = await pool.query(
      "INSERT INTO operations(idempotency_key,tenant_id,workspace_id,name,result) VALUES($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING RETURNING result",
      [key, p.tenantId, p.workspaceId, name, { operationId: randomUUID(), ...a }],
    );
    const row =
      created.rows[0] ??
      (
        await pool.query(
          "SELECT result FROM operations WHERE idempotency_key=$1 AND tenant_id=$2 AND workspace_id=$3 AND name=$4",
          [key, p.tenantId, p.workspaceId, name],
        )
      ).rows[0];
    requireThat(row);
    Object.assign(result, row.result);
  } else if (slug === board) Object.assign(result, await dashboard(p, name, a));
  else {
    // 本机教学数据按空间、时间及筛选条件生成可重放的分组，实际租户之间没有共享行。
    const days = Number(a.days || 7),
      channel = String(a.channel || "all");
    const labels =
      a.dimension && a.dimension !== "channel"
        ? ["新客", "复购", "会员"]
        : ["直营", "电商", "分销"];
    const amounts = labels.map((label, i) => ({
      label,
      value:
        ((parseInt(
          digest(
            [p.tenantId, p.workspaceId, a.region || "east", channel, a.dimension, label].join(":"),
          ).slice(0, 4),
          16,
        ) %
          380) +
          60 +
          i) *
        days,
    }));
    // 毛利率按各组销售额加权，不能将百分比直接相加。
    const revenue = amounts.reduce((s, r) => s + r.value, 0);
    const margin = a.metric === "margin" || a.metric === "毛利率";
    const rows = margin
      ? amounts.map(({ label, value }) => ({ label, value: 15 + (value % 23) }))
      : amounts;
    const total = margin
      ? Number(
          (rows.reduce((sum, r, i) => sum + r.value * amounts[i].value, 0) / revenue).toFixed(2),
        )
      : revenue;
    const unit = margin ? "%" : "元";
    Object.assign(result, {
      rows,
      total,
      unit,
      summary:
        `区域 ` +
        String(a.region || "east") +
        " · " +
        channel +
        " · 近 " +
        days +
        (margin ? " 天毛利率 " : " 天成交额 ") +
        total +
        unit +
        (a.dimension && a.dimension !== "channel" ? " · " + String(a.dimension) : ""),
      profile: {
        count: rows.length,
        missing: 0,
        min: Math.min(...rows.map((r) => r.value)),
        max: Math.max(...rows.map((r) => r.value)),
      },
      roi: revenue / (days * 250),
      conversions: Math.floor(revenue / 51),
      sample: true,
    });
  }
  return { content: [{ type: "text", text: JSON.stringify(result) }], structuredContent: result };
}
