import { randomUUID } from "node:crypto";
import type { EvalCase } from "../../../contracts/evalops.ts";
import { reject } from "../../platform/errors.ts";
import type { SqlClient } from "../../platform/db/index.ts";
import { appendAudit } from "../../platform/db/append-audit.ts";

type Scope = { tenantId: string; workspaceId: string };
type Source = Pick<EvalCase["source_ref"], "kind" | "task_id">;

export async function auditEvalOps(
  db: SqlClient,
  scope: Scope,
  actorUserId: string,
  action: string,
  targetId: string | null = null,
  summary: Record<string, string | number | boolean> = {},
) {
  const id = randomUUID();
  await appendAudit(db, {
    id,
    eventKey: id,
    ...scope,
    actorUserId,
    action: `evalops.${action}`,
    targetType: "evalops",
    targetId,
    outcome: "success",
    safeSummary: summary,
  });
}

export async function findCaseBySource(db: SqlClient, scope: Scope, ref: Source) {
  if (ref.kind !== "run") reject("validation_failed");
  const result = await db.query<{ payload: EvalCase }>(
    "SELECT payload FROM web.evalops_case WHERE tenant_id=$1 AND workspace_id=$2 AND source_kind=$3 AND task_id=$4",
    [scope.tenantId, scope.workspaceId, ref.kind, ref.task_id],
  );
  return result.rows[0]?.payload ?? null;
}

export async function getCase(db: SqlClient, scope: Scope, id: string, version: number) {
  const result = await db.query<{ payload: EvalCase }>(
    "SELECT payload FROM web.evalops_case WHERE tenant_id=$1 AND workspace_id=$2 AND source_kind='run' AND case_id=$3 AND case_version=$4",
    [scope.tenantId, scope.workspaceId, id, version],
  );
  return result.rows[0]?.payload ?? null;
}

// Keep payloads in PostgreSQL until the source check and page selection have completed.
export async function listTaskIds(db: SqlClient, scope: Scope) {
  const { rows } = await db.query<{ task_id: string }>(
    `SELECT task_id FROM web.evalops_case
     WHERE tenant_id=$1 AND workspace_id=$2 AND source_kind='run'
     ORDER BY task_id`,
    [scope.tenantId, scope.workspaceId],
  );
  return rows.map((r) => r.task_id);
}

/** Caller supplies a validated snapshot and a READ COMMITTED transaction.
 * A separate SELECT after a conflict sees the concurrent winner without overwriting it.
 */
export async function insertCase(db: SqlClient, item: EvalCase) {
  const { tenant_id: tenantId, workspace_id: workspaceId, source_ref: ref } = item;
  if (ref.kind !== "run") reject("validation_failed");
  const scope = { tenantId, workspaceId };
  const inserted = await db.query(
    `INSERT INTO web.evalops_case
     (tenant_id,workspace_id,source_kind,task_id,case_id,case_version,created_at,payload)
     VALUES($1,$2,$3,$4,$5,$6,$7,$8::jsonb)
     ON CONFLICT(tenant_id,workspace_id,source_kind,task_id) DO NOTHING`,
    [
      tenantId,
      workspaceId,
      ref.kind,
      ref.task_id,
      item.case_id,
      item.case_version,
      item.created_at,
      JSON.stringify(item),
    ],
  );
  const created = inserted.rowCount === 1;
  const saved = created ? item : await findCaseBySource(db, scope, ref);
  if (!saved) throw new Error("Case insertion did not resolve to a stored version");
  await auditEvalOps(
    db,
    scope,
    item.created_by,
    created ? "case.created" : "case.reused",
    saved.case_id,
    {
      kind: ref.kind,
      version: saved.case_version,
    },
  );
  return { item: saved, created };
}
