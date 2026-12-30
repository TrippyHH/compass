import { randomBytes } from "node:crypto";
import { z } from "zod";
import { origin, endpointPolicy, seal } from "./security.ts";
import {
  principal,
  digest,
  admin,
  mask,
  visible,
  fingerprint,
  quality,
  requireThat,
  Denied,
  type Tool,
  type Obj,
  type Principal,
} from "./policy.ts";
import { pool, tx, audit, catalog, record } from "./store.ts";
import { inspect, remote } from "./transport.ts";
import { register } from "./builtin.ts";
import { decide, propose, search } from "./governance.ts";

const server = z.object({
  slug: z.string().regex(/^[a-z][a-z0-9_-]{1,38}$/),
  endpoint: z.url(),
  credential: z.string().max(4096).default(""),
  scope: z.enum(["workspace", "tenant", "workspace_shared", "tenant_shared"]).default("workspace"),
  tools: z
    .array(
      z.object({
        remote: z.string(),
        risk: z.enum(["L1", "L2", "L3", "L4"]).default("L3"),
        tags: z.array(z.string().max(60)).max(20).default([]),
      }),
    )
    .max(128)
    .optional(),
});
const policy = z.object({
  roles: z.array(z.string()).optional(),
  regions: z.array(z.string()).optional(),
  maxAmount: z.number().nonnegative().max(50000).optional(),
  readOnly: z.boolean().optional(),
});
const publicTool = (t: Tool) => ({
  id: t.id,
  slug: t.slug,
  remote: t.remote,
  name: t.name,
  state: t.state,
  policy: t.policy,
  description: t.definition.description,
  score: t.score,
  risk: t.risk,
  hash: t.hash,
  tags: t.tags,
  serverId: t.serverId,
  replacement: t.replacement,
});
const states: Record<string, string[]> = {
  draft: ["staging", "retired"],
  staging: ["published", "retired", "draft"],
  published: ["deprecated", "quarantined"],
  deprecated: ["retired", "published", "quarantined"],
  quarantined: ["retired"],
  degraded: ["published", "quarantined", "retired"],
  retired: [],
};
const role = z.enum(["admin", "analyst", "viewer", "ops_manager", "auditor"]);
function csv(items: Obj[]) {
  const fields = [
    "id",
    "createdAt",
    "actor",
    "traceId",
    "callId",
    "name",
    "source",
    "phase",
    "decision",
    "details",
  ];
  const cell = (x: unknown) => {
    const s = typeof x === "object" ? JSON.stringify(x) : String(x ?? "");
    return '"' + (/^\s*[=+\-@]/.test(s) ? "'" : "") + s.replaceAll('"', '""') + '"';
  };
  return [fields.join(","), ...items.map((r) => fields.map((k) => cell(r[k])).join(","))].join(
    "\r\n",
  );
}
export async function manage(p: Principal, path: string, method: string, b: Obj) {
  const scope = [p.tenantId, p.workspaceId],
    canManage = admin(p) && p.scopes.includes("manage");
  const [kind, id, action] = path.split("/");
  if (
    kind === "approvals" &&
    p.source === "compass" &&
    method === "POST" &&
    p.scopes.includes("tools")
  ) {
    if (id === "propose") return propose(p, b);
    if (action === "decide") return decide(p, id, String(b.decision));
  }
  if (kind === "audit" || kind === "alerts" || kind === "approvals") {
    requireThat(p.scopes.includes("audit") || canManage);
    if (kind === "audit") {
      const download = id === "export" && method === "POST";
      requireThat(download || method === "GET");
      if (download) await audit(p, "audit/export", "allowed", {}, undefined, "export");
      const limit = download ? 10000 : Math.max(1, Math.min(200, Number(b.limit || 50))),
        page = Math.max(1, Number(b.page || 1));
      const args = [
        ...scope,
        b.source || null,
        b.decision || null,
        b.name || null,
        b.traceId || null,
        b.actor || null,
        b.hash || null,
        b.from || null,
        b.to || null,
      ];
      const { rows } = await pool.query(
        `SELECT id,actor,workspace_id "workspaceId",trace_id "traceId",call_id "callId",name,source,phase,decision,details,created_at "createdAt",count(*) over() total
 FROM tool_audit_log WHERE tenant_id=$1 AND workspace_id=$2 AND ($3::text is null OR source=$3) AND ($4::text is null OR decision=$4) AND ($5::text is null OR name=$5) AND ($6::text is null OR trace_id=$6) AND ($7::text is null OR actor::text=$7) AND ($8::text is null OR details->>'hash'=$8) AND ($9::timestamptz is null OR created_at>=$9) AND ($10::timestamptz is null OR created_at<=$10) ORDER BY id DESC LIMIT $11 OFFSET $12`,
        [...args, limit, download ? 0 : (page - 1) * limit],
      );
      return download ? csv(rows) : { items: rows, total: Number(rows[0]?.total || 0) };
    }
    if (kind === "alerts" && method === "PATCH") {
      requireThat(canManage);
      await pool.query(
        "UPDATE alerts SET status='closed' WHERE tenant_id=$1 AND workspace_id=$2 AND id=$3",
        [...scope, id],
      );
      await audit(p, path, "allowed");
      return { ok: true };
    }
    requireThat(method === "GET");
    return {
      items:
        kind === "alerts"
          ? await alerts(p)
          : (
              await pool.query(
                'SELECT id,status,tool_id "toolId",actor,approver,proposal_hash "proposalHash",expires_at "expiresAt" FROM approvals WHERE tenant_id=$1 AND workspace_id=$2 ORDER BY expires_at DESC LIMIT 200',
                scope,
              )
            ).rows,
    };
  }
  requireThat(canManage);
  const tools = await catalog(p);
  if (method === "GET") {
    const servers = (
      await pool.query(
        "SELECT id,slug,endpoint,scope,state,builtin FROM servers WHERE tenant_id=$1 AND (workspace_id=$2 OR workspace_id IS NULL) ORDER BY slug",
        scope,
      )
    ).rows;
    const tokens = (
      await pool.query(
        'SELECT id,prefix,subject,expires_at "expiresAt",revoked_at "revokedAt" FROM tokens WHERE tenant_id=$1 AND workspace_id=$2 ORDER BY expires_at DESC',
        scope,
      )
    ).rows;
    const qualityRows = (
      await pool.query(
        `SELECT name,count(*)::int calls,round(100*avg((decision='allowed')::int),1) success,
 percentile_cont(0.95) WITHIN GROUP(ORDER BY (details->>'ms')::float) p95,
 round(100*avg((decision='invalid_parameters')::int),1) invalid,
 round(100*avg((decision='upstream_error')::int),1) errors FROM tool_audit_log
 WHERE tenant_id=$1 AND workspace_id=$2 AND created_at>now()-$3::interval AND (phase='completion' OR decision='invalid_parameters') GROUP BY name`,
        [...scope, b.period === "7d" ? "7 days" : "1 day"],
      )
    ).rows;
    const health = tools.map((t) => {
      const row = qualityRows.find((r) => r.name === t.name);
      return {
        name: t.name,
        grade:
          t.state === "degraded" ? "degraded" : Number(row?.errors) > 5 ? "warning" : "healthy",
        ...row,
      };
    });
    if (kind === "quality") return { items: health };
    if (kind === "tokens") return { items: tokens };
    if (kind === "servers") return { items: servers };
    if (kind === "policies") return { items: tools.map(publicTool) };
    if (kind === "tools" && action === "versions" && tools.some((t) => t.id === id))
      return {
        items: (await pool.query("SELECT * FROM versions WHERE tool_id=$1 ORDER BY id DESC", [id]))
          .rows,
      };
    requireThat(kind === "overview", "not_found", 404);
    return {
      url: origin + "/mcp",
      servers,
      tokens,
      tools: tools.map(publicTool),
      alerts: await alerts(p),
      quality: health,
      approvals: (
        await pool.query(
          "SELECT id,status,actor FROM approvals WHERE tenant_id=$1 AND workspace_id=$2 ORDER BY expires_at DESC LIMIT 50",
          scope,
        )
      ).rows,
    };
  }
  await audit(p, path, "allowed");
  if (path === "search/dry-run") {
    const simulated = { ...p, roles: [role.parse(b.role ?? "analyst")] };
    const available = tools.filter((t) => visible(simulated, t));
    return { ...search(available, b), excluded: tools.length - available.length };
  }
  if (kind === "tokens" && method === "POST") {
    const user = principal.parse({
      ...p,
      source: "external",
      userId: b.userId ?? p.userId,
      roles: z
        .array(role)
        .min(1)
        .parse(b.roles || ["analyst"]),
      scopes: z.array(z.literal("tools")).parse(b.scopes || ["tools"]),
    });
    const ttl = z
      .number()
      .int()
      .min(1)
      .max(2592000)
      .parse(b.ttlSeconds ?? 86400);
    return tx(async (db) => {
      let subject = user;
      if (id) {
        requireThat(action === "revoke" || action === "rotate");
        const r = (
          await db.query(
            "UPDATE tokens SET revoked_at=now() WHERE tenant_id=$1 AND workspace_id=$2 AND id=$3 AND revoked_at IS NULL RETURNING subject",
            [...scope, id],
          )
        ).rows[0];
        requireThat(r);
        if (action === "revoke") return { ok: true };
        subject = r.subject;
      }
      const token = "cgw_live_" + randomBytes(32).toString("base64url");
      const result = await db.query(
        "INSERT INTO tokens(tenant_id,workspace_id,subject,digest,prefix,expires_at) VALUES($1,$2,$3,$4,$5,now()+$6*interval '1 second') RETURNING id",
        [...scope, subject, digest(token), token.slice(0, 15), ttl],
      );
      return { id: result.rows[0].id, token };
    });
  }
  if (kind === "servers" && method === "POST") {
    const data = server.parse(b);
    const endpoint = endpointPolicy(data.endpoint).href;
    const s = { slug: data.slug, endpoint, builtin: false, credential: null };
    const defs = await inspect(p, s, data.credential);
    const resources = await remote(p, s, "resources/list", {}, "", undefined, data.credential);
    const items = defs.map((d) => ({
      remote: d.name,
      ...quality(d),
      description: String(d.description || "").slice(0, 500),
    }));
    if (id === "probe") return { tools: items, resources: mask(resources.resources) };
    requireThat(!id && data.tools?.length, "select_tools", 422);
    await tx(async (db) => {
      const vault = data.credential ? seal(data.credential, p.tenantId + ":" + s.slug) : null;
      const result = await db.query(
        "INSERT INTO servers(tenant_id,workspace_id,slug,scope,endpoint,credential,state) VALUES($1,$2,$3,$4,$5,$6,'published') RETURNING id",
        [
          p.tenantId,
          data.scope.startsWith("workspace") ? p.workspaceId : null,
          s.slug,
          data.scope,
          endpoint,
          vault,
        ],
      );
      for (const chosen of data.tools!) {
        const definition = defs.find((d) => d.name === chosen.remote);
        requireThat(definition && quality(definition).score >= 60, "low_quality", 422);
        await register(
          db,
          result.rows[0].id,
          data.slug,
          p,
          definition,
          chosen.risk,
          chosen.tags,
          "draft",
        );
      }
    });
    return { tools: (await catalog(p)).filter((t) => t.slug === s.slug).map(publicTool) };
  }
  if (kind === "servers" && method === "PATCH") {
    const affected = tools.filter((t) => t.serverId === id);
    requireThat(affected.length && states[affected[0].serverState].includes(String(b.state)));
    await pool.query("UPDATE servers SET state=$1 WHERE id=$2", [b.state, id]);
    return { ok: true };
  }
  const t = tools.find((t) => t.id === (kind === "tools" ? id : b.toolId) || t.name === b.name);
  requireThat(t, "not_found", 404);
  if (path === "redteam/simulate") {
    requireThat(t.builtin && process.env.MCP_GATEWAY_REDTEAM_SIMULATION_ENABLED === "true");
    await pool.query("UPDATE tools SET mode=$1 WHERE id=$2", [
      z.enum(["normal", "drift", "timeout"]).parse(b.mode),
      t.id,
    ]);
    return { ok: true };
  }
  if (path === "policies" && method === "PUT") {
    const rule = policy.parse(b.policy ?? b);
    await tx(async (db) => {
      await db.query("UPDATE tools SET policy=$2 WHERE id=$1", [t.id, rule]);
      await record(db, t.id, p.userId, "调整权限策略");
    });
    return { ok: true };
  }
  requireThat(kind === "tools" && method === "POST");
  const reason = z.string().trim().min(1).max(300).parse(b.reason);
  if (action === "resign-schema") {
    const current = (await inspect(p, t)).find((d) => d.name === t.remote);
    requireThat(
      current &&
        t.state === "quarantined" &&
        b.hash === fingerprint(current) &&
        quality(current).score >= 60,
    );
    await tx(async (db) => {
      await db.query(
        "UPDATE tools SET definition=$2,hash=$3,state='published',score=$4,failures=0 WHERE id=$1 AND state='quarantined'",
        [t.id, current, b.hash, quality(current).score],
      );
      await db.query("UPDATE alerts SET status='closed' WHERE tool_id=$1", [t.id]);
      await record(db, t.id, p.userId, reason);
    });
    return { ok: true };
  }
  if (action === "lifecycle") {
    const state = String(b.state);
    requireThat(states[t.state]?.includes(state) && t.score >= 60, "invalid_transition", 409);
    if (state === "published") {
      const current = (await inspect(p, t)).find((d) => d.name === t.remote);
      requireThat(
        current && fingerprint(current) === t.hash && quality(current).score >= 60,
        "schema_drift",
        409,
      );
    }
    if (
      ["quarantined", "retired"].includes(state) &&
      !b.confirm &&
      (
        await pool.query(
          "SELECT 1 FROM approvals WHERE tool_id=$1 AND status IN ('pending','approved','executing') AND expires_at>now()",
          [t.id],
        )
      ).rowCount
    )
      throw new Denied("active_dependency", 409);
    await tx(async (db) => {
      const change = await db.query(
        "UPDATE tools SET state=$1,failures=0,replacement=$4 WHERE id=$2 AND state=$3",
        [state, t.id, t.state, b.replacement || null],
      );
      requireThat(change.rowCount, "conflict", 409);
      await record(db, t.id, p.userId, reason);
    });
    return { ok: true };
  }
  throw new Denied("not_found", 404);
}
async function alerts(p: Principal) {
  return (
    await pool.query(
      'SELECT a.*,a.created_at "createdAt",s.slug,t.remote FROM alerts a JOIN tools t ON a.tool_id=t.id JOIN servers s ON t.server_id=s.id WHERE a.tenant_id=$1 AND a.workspace_id=$2 ORDER BY a.created_at DESC LIMIT 100',
      [p.tenantId, p.workspaceId],
    )
  ).rows;
}
