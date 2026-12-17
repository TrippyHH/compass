import type { SqlClient } from "./index.ts";
import type { AuditEntry } from "../application-types.ts";

// Audit events use the same database transaction as the mutation.
export async function appendAudit(client: SqlClient, entry: AuditEntry) {
  await client.query(
    "INSERT INTO web.audit_event(id,event_key,actor_user_id,tenant_id,workspace_id,action,target_type,target_id,outcome,safe_summary) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb)",
    [
      entry.id,
      entry.eventKey,
      entry.actorUserId,
      entry.tenantId,
      entry.workspaceId,
      entry.action,
      entry.targetType,
      entry.targetId,
      entry.outcome,
      JSON.stringify(entry.safeSummary),
    ],
  );
}
