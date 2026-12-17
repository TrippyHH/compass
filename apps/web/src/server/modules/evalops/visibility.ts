import type { components } from "../../../generated/api";

export type Available = components["schemas"]["EvalAvailable"];
export type Scope = { tenantId: string; workspaceId: string };

// 候选列表、选项和字典统计共用来源复核后的同一授权边界。
export const allowed = `allowed AS MATERIALIZED (
      SELECT c.case_id FROM web.evalops_case c
      JOIN jsonb_to_recordset($3::jsonb) AS r(run_id text,run_ids jsonb) ON c.task_id=r.run_id
      WHERE c.tenant_id=$1 AND c.workspace_id=$2 AND c.source_kind='run'
        AND c.payload #> '{source_ref,run_ids}' <@ r.run_ids
    )`;
export function scopeArgs(scope: Scope, current: Map<string, Available>) {
  const refs = Array.from(current.values(), ({ run_id, run_ids }) => ({ run_id, run_ids }));
  return [scope.tenantId, scope.workspaceId, JSON.stringify(refs)];
}
