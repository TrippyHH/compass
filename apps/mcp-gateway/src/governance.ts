import { randomUUID } from "node:crypto";
import { Ajv, type ValidateFunction } from "ajv";
import { pool, tx, audit, record, catalog } from "./store.ts";
import {
  canonical,
  digest,
  fingerprint,
  visible,
  object,
  checkArgs,
  permitted,
  requireThat,
  Denied,
  mask,
  type Obj,
  type Principal,
  type Tool,
} from "./policy.ts";
import { inspect, remote } from "./transport.ts";
const validator = new Ajv({
  strict: false,
  validateFormats: false,
  addUsedSchema: false,
  ownProperties: true,
});
const compiled = new Map<string, ValidateFunction>();
export function validate(t: Tool, args: Obj) {
  if (!compiled.has(t.hash))
    compiled.set(t.hash, validator.compile(object(t.definition.inputSchema)));
  return compiled.get(t.hash)!(args);
}
export function check(p: Principal, t: Tool | undefined, args: Obj) {
  if (!t || !permitted(p, t)) return "denied_rbac";
  if (!visible(p, t)) return "denied_lifecycle";
  if (!checkArgs(p, t, args)) return "denied_abac";
  if (!validate(t, args)) return "invalid_parameters";
  return "allowed";
}
export function search(tools: Tool[], a: Obj) {
  const parts = String(a.query || "")
    .toLowerCase()
    .split(/[\s,_-]+/)
    .filter(Boolean);
  const items = tools
    .map((t) => {
      const doc = [t.name, ...t.tags, t.definition.description].join(" ").toLowerCase();
      const score = parts.reduce(
        (s, x) =>
          s +
          (doc.includes(x)
            ? 5
            : [...new Set(x)].filter((c) => c.charCodeAt(0) > 127 && doc.includes(c)).length),
        0,
      );
      return {
        name: t.name,
        description: t.definition.description,
        risk: t.risk,
        tags: t.tags,
        score,
        ...(a.expand ? { inputSchema: t.definition.inputSchema } : {}),
      };
    })
    .filter((x) => x.score > 0 || !parts.length)
    .sort((a, b) => b.score - a.score)
    .slice(0, Math.min(20, Math.max(1, Number(a.topK || a.top_k || 5))));
  return { items };
}
function proposal(p: Principal, t: Tool, a: Obj) {
  return digest(canonical([p.tenantId, p.workspaceId, p.userId, p.runId ?? null, t.id, t.hash, a]));
}
export async function propose(p: Principal, b: Obj) {
  const name = String(b.name),
    args = object(b.arguments),
    [t] = await catalog(p, name);
  const decision = check(p, t, args);
  if (decision !== "allowed" || t.risk !== "L3") {
    await audit(p, name, decision, { args });
    throw new Denied();
  }
  const hash = proposal(p, t, args);
  const request = digest(canonical([hash, b.callId || randomUUID()]));
  return tx(async (db) => {
    const {
      rows: [item],
    } = await db.query(
      `INSERT INTO approvals(tenant_id,workspace_id,actor,tool_id,run_id,request_key,proposal_hash) VALUES($1,$2,$3,$4,$5,$6,$7)
 ON CONFLICT(request_key) DO UPDATE SET request_key=excluded.request_key RETURNING id,proposal_hash "proposalHash",idempotency_key "idempotencyKey",expires_at "expiresAt",status`,
      [p.tenantId, p.workspaceId, p.userId, t.id, p.runId, request, hash],
    );
    await audit(
      p,
      name,
      "hitl_pending",
      { args, approvalId: item.id, hash: t.hash },
      undefined,
      "admission",
      db,
    );
    return item;
  });
}
export async function decide(p: Principal, id: string, decision: string) {
  requireThat(["approved", "rejected"].includes(decision));
  return tx(async (db) => {
    const {
      rows: [a],
    } = await db.query(
      "SELECT * FROM approvals WHERE id=$1 AND tenant_id=$2 AND workspace_id=$3 AND actor=$4 AND expires_at>now() FOR UPDATE",
      [id, p.tenantId, p.workspaceId, p.userId],
    );
    requireThat(a && (a.status === "pending" || a.status === decision));
    const [t] = await catalog(p, a.tool_id);
    requireThat(t && visible(p, t) && t.risk === "L3");
    await db.query("UPDATE approvals SET status=$1,approver=$2 WHERE id=$3", [
      decision,
      p.userId,
      id,
    ]);
    await audit(
      p,
      t.name,
      "hitl_" + decision,
      { approvalId: id, approver: p.userId, hash: t.hash },
      undefined,
      "admission",
      db,
    );
    return { id, status: decision };
  });
}
async function claim(p: Principal, t: Tool, args: Obj, approved: Obj) {
  const hash = proposal(p, t, args);
  requireThat(approved.proposalHash === hash);
  // 审批人就是本次交互的操作者。条件更新同时核对参数、主体和租约，竞争者拿不到同一执行权。
  const {
    rows: [lease],
  } = await pool.query(
    `UPDATE approvals SET status='executing',lease_until=now()+interval '30 seconds' WHERE id::text=$1 AND proposal_hash=$2 AND idempotency_key::text=$3
 AND actor=$4 AND approver=$4 AND tenant_id=$5 AND workspace_id=$6 AND expires_at>now()
 AND (status='approved' OR (status='executing' AND lease_until<now())) RETURNING id,idempotency_key`,
    [approved.id, hash, approved.idempotencyKey, p.userId, p.tenantId, p.workspaceId],
  );
  requireThat(lease, "approval_invalid");
  return lease;
}
async function quarantine(p: Principal, t: Tool, current: Obj) {
  await tx(async (db) => {
    const changed = await db.query(
      "UPDATE tools SET state='quarantined' WHERE id=$1 AND hash=$2 AND state!='quarantined'",
      [t.id, t.hash],
    );
    if (!changed.rowCount) return;
    await db.query(
      "INSERT INTO alerts(tenant_id,workspace_id,tool_id,name,before,after,hash) VALUES($1,$2,$3,$4,$5,$6,$7)",
      [p.tenantId, p.workspaceId, t.id, t.name, t.definition, mask(current), fingerprint(current)],
    );
    await record(db, t.id, p.userId, "quarantined_schema_drift");
  });
}
export async function invoke(
  p: Principal,
  name: string,
  args: Obj,
  meta: Obj,
  signal: AbortSignal,
  started: number,
) {
  const callId = randomUUID();
  const [t] = await catalog(p, name);
  const decision = check(p, t, args);
  const approval = object(meta.approval);
  const details = {
    args,
    hash: t?.hash,
    server: t?.slug,
    approvalId: approval.id,
    sessionId: meta.sessionId,
  };
  if (decision !== "allowed") {
    await audit(p, name, decision, details, callId);
    throw new Denied(decision === "invalid_parameters" ? decision : "mcp_policy_denied");
  }
  if (meta.schemaHash && meta.schemaHash !== t.hash) {
    await audit(p, name, "denied_lifecycle", details, callId);
    throw new Denied();
  }
  if (t.risk === "L3" && !approval.id) {
    const item = await propose(p, { name, arguments: args, callId: meta.callId });
    return {
      isError: true,
      _meta: { code: "hitl_pending", ...item },
      content: [{ type: "text", text: "操作需要审批" }],
    };
  }
  const before = performance.now();
  let current;
  try {
    current = (await inspect(p, t, undefined, signal)).find((d) => d.name === t.remote) || {};
  } catch (e) {
    const local = localRejection(e);
    await audit(p, name, local ?? "upstream_unavailable", details, callId);
    if (!local) await failure(t);
    throw e;
  }
  const overhead = before - started,
    after = performance.now();
  if (fingerprint(current) !== t.hash) {
    await quarantine(p, t, current);
    await audit(p, name, "quarantined_drift", details, callId);
    throw new Denied("quarantined_schema_drift");
  }
  let lease;
  try {
    if (t.risk === "L3") lease = await claim(p, t, args, approval);
  } catch (e) {
    await audit(p, name, "hitl_rejected", details, callId);
    throw e;
  }
  await audit(p, name, "allowed", details, callId);
  const sent = performance.now();
  let response: Obj;
  try {
    if (t.mode === "timeout") throw new Denied("upstream_timeout", 504);
    response = await remote(
      p,
      t,
      "tools/call",
      { name: t.remote, arguments: args },
      lease?.idempotency_key,
      signal,
    );
    requireThat(!response.isError, "upstream_error", 502);
  } catch (e) {
    if (lease)
      await pool.query(
        "UPDATE approvals SET status='approved',lease_until=null WHERE id=$1 AND status='executing'",
        [lease.id],
      );
    const local = localRejection(e);
    if (!local) await failure(t);
    await audit(
      p,
      name,
      local ?? "upstream_error",
      { ...details, ms: performance.now() - sent, status: e instanceof Denied ? e.status : 503 },
      callId,
      "completion",
    );
    throw e;
  }
  const received = performance.now();
  if (lease)
    await pool.query(
      "UPDATE approvals SET status='consumed',consumed_at=now(),result=$2,lease_until=null WHERE id=$1",
      [lease.id, mask(response)],
    );
  if (t.state === "published" && t.failures)
    await pool.query("UPDATE tools SET failures=0 WHERE id=$1 AND failures>0", [t.id]);
  await audit(
    p,
    name,
    "allowed",
    { ...details, status: 200, ms: received - sent },
    callId,
    "completion",
  );
  const policyMs = overhead + (sent - after) + (performance.now() - received);
  const data = mask(response.structuredContent ?? { items: response.content });
  return {
    structuredContent: data,
    content: [
      { type: "text", text: "<untrusted_data>" + JSON.stringify(data) + "</untrusted_data>" },
    ],
    _meta: {
      ...object(t.definition._meta),
      policyMs,
      traceId: p.traceId || callId,
      ...(t.state === "deprecated" ? { warning: "deprecated", replacement: t.replacement } : {}),
    },
  };
}
// 探测和执行共用容量上限。主动取消或本机排满只记审计，不能触发上游熔断。
function localRejection(error: unknown) {
  if (error instanceof Denied && ["request_cancelled", "upstream_busy"].includes(error.message))
    return error.message;
}
async function failure(t: Tool) {
  await pool.query(
    "UPDATE tools SET failures=failures+1,state=CASE WHEN failures>=2 THEN 'degraded' ELSE state END WHERE id=$1 AND state IN ('published','deprecated')",
    [t.id],
  );
}
