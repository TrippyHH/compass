import pg from "pg";
import { randomUUID } from "node:crypto";
import { mask, type Principal, type Tool, type Obj } from "./policy.ts";
export const pool = new pg.Pool({
  connectionString: process.env.MCP_GATEWAY_DATABASE_URL,
  max: 16,
  connectionTimeoutMillis: 4000,
  options: "-c search_path=gateway,pg_catalog",
});
export type DB = pg.Pool | pg.PoolClient;
export async function tx<T>(work: (db: pg.PoolClient) => Promise<T>) {
  const db = await pool.connect();
  try {
    await db.query("begin");
    const result = await work(db);
    await db.query("commit");
    return result;
  } catch (e) {
    await db.query("rollback");
    throw e;
  } finally {
    db.release();
  }
}
export async function catalog(p: Principal, name?: string) {
  return (
    await pool.query<Tool>(
      `SELECT t.*,s.slug,s.builtin,s.endpoint,s.credential,s.id "serverId",s.state "serverState"
 FROM tools t JOIN servers s ON t.server_id=s.id WHERE s.tenant_id=$1 AND (s.workspace_id IS NULL OR s.workspace_id=$2)
 AND ($3::text IS NULL OR t.name=$3 OR t.id::text=$3) ORDER BY t.name`,
      [p.tenantId, p.workspaceId, name ?? null],
    )
  ).rows;
}
export async function audit(
  p: Principal,
  name: string,
  decision: string,
  details: Obj = {},
  callId: string = randomUUID(),
  phase = "admission",
  db: DB = pool,
) {
  await db.query(
    `INSERT INTO tool_audit_log(tenant_id,workspace_id,actor,trace_id,call_id,source,name,phase,decision,details)
 VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)`,
    [
      p.tenantId,
      p.workspaceId,
      p.userId,
      p.traceId || callId,
      callId,
      p.source,
      name.slice(0, 128),
      phase,
      decision,
      mask({ ...details, runId: p.runId }),
    ],
  );
}
export async function record(db: DB, id: string, user: string, reason: string) {
  await db.query(
    "INSERT INTO versions(tool_id,actor,state,reason,snapshot) SELECT id,$2,state,$3,to_jsonb(tools) FROM tools WHERE id=$1",
    [id, user, reason],
  );
}
