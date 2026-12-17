import "server-only";
import { z } from "zod";
import { GOAL_REQUEST_PREFIX } from "../../client/analysis-goal-mode";
import { databasePool } from "../platform/db";

const interaction = z.strictObject({
  mode: z.enum(["chat", "manual_goal", "other"]),
  entry: z.enum(["boards", "session", "new_chat", "prompt", "other"]),
  prefilled: z.array(z.boolean()).max(32),
});

type Scope = { tenantId: string; workspaceId: string };
const label = z
  .string()
  .min(1)
  .max(256)
  .regex(/\S/)
  .refine((s) => !s.includes("\0"));
const departments = z.array(z.object({ id: label, name: label }));
const snapshotBudgetMs = 50;
type Submit = {
  question: string;
  sessionId?: string | null;
  constraints?: { toolSelection?: { skillIds?: string[] | null } } | null;
};

// 仅借用空闲连接。可选组织快照失败不占用授权事务或等待连接池排队。
async function organization(scope: Scope, userId: string, budget: AbortSignal) {
  const pool = databasePool();
  if (pool.idleCount === 0 || pool.waitingCount > 0) return;
  const client = await pool.connect();
  if (budget.aborted) {
    client.release();
    return;
  }
  let discard = true;
  try {
    const statement = {
      // 64 个 UUID 加上最短名称也超过报头上限，停止读取并舍弃整组。
      text: `SELECT t.name tenant_name,w.name workspace_name,
        (SELECT CASE WHEN count(*) < 64 THEN
          COALESCE(jsonb_agg(to_jsonb(d) ORDER BY d.id),'[]'::jsonb) END
         FROM (
          SELECT s.scope_id id, s.department_key name
          FROM web.tenant_member m
          JOIN web.semantic_scope_memberships a ON a.tenant_id=m.tenant_id AND a.tenant_member_id=m.id
          JOIN web.semantic_scopes s ON s.tenant_id=a.tenant_id AND s.scope_id=a.scope_id
          WHERE m.tenant_id=t.id AND m.user_id=$3 AND m.status='active' AND a.revoked_at IS NULL
          AND a.valid_from<=now() AND s.kind='department' AND (s.workspace_id IS NULL OR s.workspace_id=w.id)
          LIMIT 64
         ) d) departments
        FROM web.tenant t JOIN web.workspace w ON w.tenant_id=t.id
        WHERE t.id=$1 AND w.id=$2 AND t.status='active' AND w.status='active'`,
      values: [scope.tenantId, scope.workspaceId, userId],
      query_timeout: snapshotBudgetMs,
    };
    const result = await client.query(statement);
    discard = false;
    const row = result.rows[0];
    if (!row) return;
    // 部门列表整组保留。某个可选名称不合法时仍保留其他有效字段。
    return {
      tenant_name: label.safeParse(row.tenant_name).data,
      workspace_name: label.safeParse(row.workspace_name).data,
      departments: departments.safeParse(row.departments).data,
    };
  } finally {
    client.release(discard);
  }
}

// 空闲数量与取得连接间也有竞争，预算覆盖取连接和读取两个阶段。
async function optionalOrganization(scope: Scope, userId: string) {
  const budget = AbortSignal.timeout(snapshotBudgetMs);
  return Promise.race([
    organization(scope, userId, budget).catch(() => undefined),
    new Promise<undefined>((resolve) =>
      budget.addEventListener("abort", () => resolve(undefined), { once: true }),
    ),
  ]);
}

function terminal(agent: string) {
  if (/iPad|Tablet|Android(?!.*Mobile)/i.test(agent)) return "tablet";
  if (/iPhone|Mobile|Windows Phone/i.test(agent)) return "phone";
  if (/Windows|Macintosh|Linux|CrOS/i.test(agent)) return "desktop";
  return "other";
}

export async function submissionHeaders(
  request: Request,
  command: Record<string, unknown>,
  scope: Scope,
  userId: string,
): Promise<Record<string, string>> {
  const raw = request.headers.get("X-Compass-Interaction");
  if (!raw || raw.length > 512) return {};
  try {
    const input = interaction.parse(JSON.parse(raw));
    // command 已经过 SessionSubmit 契约验证。仅接受最终选择中的位置，忽略客户端身份信息。
    const submit = command as Submit;
    const selected = submit.constraints?.toolSelection?.skillIds ?? [];
    const manual = input.mode === "manual_goal";
    if (manual && !submit.question.startsWith(GOAL_REQUEST_PREFIX)) return {};
    const known = selected.length === input.prefilled.length;
    const basic = {
      input_mode: input.mode,
      ...(manual ? { goal_prefix: GOAL_REQUEST_PREFIX } : {}),
      entry: submit.sessionId ? "session" : input.entry,
      device_type: terminal(request.headers.get("user-agent") ?? ""),
      skill_sources_known: known,
      prefill_ids: known ? selected.filter((_, index) => input.prefilled[index]) : [],
    };
    const org = await optionalOrganization(scope, userId);
    const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");
    // 优先保留完整部门。超出报头预算时继续保存发起模式与逐项技能来源。
    for (const extra of [org, { departments: org?.departments }, undefined]) {
      const encoded = encode({ ...basic, ...extra });
      if (encoded.length <= 4096) return { "X-Compass-Submission": encoded };
    }
    return {};
  } catch {
    return {};
  }
}
