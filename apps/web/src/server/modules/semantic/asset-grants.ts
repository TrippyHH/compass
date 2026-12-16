import "server-only";
import { randomUUID } from "node:crypto";
import type { SqlClient } from "../../platform/db";
import { ApplicationError } from "../../platform/errors";
import type { SemanticActorContext } from "./types";
import { checkOrStoreIdempotentEvent } from "./catalog";

/**
 * 读取工作区「资产授权」抽屉所需数据：
 * 部门列表、有效租户/工作区成员、非个人发布范围的组织实体/指标以及当前使用授权状态。
 */
export async function getAssetGrantsView(client: SqlClient, actor: SemanticActorContext) {
  if (actor.tenantRole !== "admin" && !actor.permissions.has("semantics.manage")) {
    throw new ApplicationError("forbidden", "需要语义治理权限方可管理资产使用授权。");
  }
  const departments = await client.query<{
    scope_id: string;
    department_key: string;
    display_name: string;
  }>(
    `SELECT scope_id, department_key, display_name
     FROM web.semantic_scopes
     WHERE tenant_id = $1 AND kind = 'department' AND status = 'active'
     ORDER BY display_name`,
    [actor.tenantId],
  );
  const members = await client.query<{
    user_id: string;
    login_name: string;
    display_name: string;
    role_key: string;
  }>(
    `SELECT u.id AS user_id, u.login_name, u.display_name, tm.role_key
     FROM web.tenant_member tm
     JOIN web.app_user u ON u.id = tm.user_id
     WHERE tm.tenant_id = $1 AND tm.status = 'active' AND u.status = 'active'
     ORDER BY u.display_name`,
    [actor.tenantId],
  );
  const assets = await client.query<{
    asset_id: string;
    kind: "entity" | "metric";
    code: string;
    domain: string;
    name: string;
    usage_scope_kind: string;
    usage_scope_name: string;
  }>(
    `SELECT DISTINCT ON (a.asset_id)
       a.asset_id, a.kind, a.code, a.domain, v.name,
       us.kind AS usage_scope_kind, us.display_name AS usage_scope_name
     FROM web.semantic_assets a
     JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
     JOIN web.semantic_versions v ON v.asset_id = a.asset_id AND v.status = 'published'
     JOIN web.semantic_scopes us ON us.scope_id = v.usage_scope_id
     WHERE a.lifecycle = 'active'
       AND a.kind IN ('entity', 'metric')
       AND us.kind <> 'personal'
       AND (os.tenant_id IS NULL OR os.tenant_id = $1)
     ORDER BY a.asset_id, v.version_no DESC`,
    [actor.tenantId],
  );
  const grants = await client.query<{
    grant_id: string;
    asset_id: string;
    target_kind: "department" | "member";
    target_scope_id: string | null;
    target_user_id: string | null;
    active: boolean;
    updated_at: string;
  }>(
    `SELECT grant_id, asset_id, target_kind, target_scope_id, target_user_id, active, updated_at
     FROM web.semantic_asset_grants
     WHERE workspace_id = $1`,
    [actor.workspaceId],
  );

  return {
    departments: departments.rows.map((d) => ({
      scopeId: d.scope_id,
      departmentKey: d.department_key,
      displayName: d.display_name,
    })),
    members: members.rows.map((m) => ({
      userId: m.user_id,
      loginName: m.login_name,
      displayName: m.display_name,
      roleKey: m.role_key,
    })),
    assets: assets.rows.map((a) => ({
      assetId: a.asset_id,
      kind: a.kind,
      code: a.code,
      domain: a.domain,
      name: a.name,
      usageScopeKind: a.usage_scope_kind,
      usageScopeName: a.usage_scope_name,
    })),
    grants: grants.rows.map((g) => ({
      grantId: g.grant_id,
      assetId: g.asset_id,
      targetKind: g.target_kind,
      targetId: g.target_kind === "department" ? g.target_scope_id! : g.target_user_id!,
      active: g.active,
      updatedAt: g.updated_at,
    })),
  };
}

/**
 * 批量授予或撤销工作区内组织实体与指标的使用权（按部门或按成员单事务提交，遵循 TECH_DESIGN §3.2）。
 * 仅调整资产使用权，不影响执行绑定与维护归属。
 */
export async function batchUpdateAssetGrants(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    mode: "department" | "member";
    targetIds: readonly string[];
    assetIds: readonly string[];
    active: boolean;
    requestKey: string;
  },
) {
  if (actor.tenantRole !== "admin" && !actor.permissions.has("semantics.manage")) {
    throw new ApplicationError("forbidden", "需要语义治理权限方可批量调整资产使用授权。");
  }
  if (input.targetIds.length === 0 || input.assetIds.length === 0) {
    throw new ApplicationError("validation_failed", "请至少选择一个授权对象与一项实体或指标。");
  }

  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "asset_grants.batch",
    input,
    async () => {
      // 1. 校验目标资产均属于非个人组织实体/指标
      const validAssets = await client.query<{ asset_id: string }>(
        `SELECT DISTINCT a.asset_id
         FROM web.semantic_assets a
         JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
         JOIN web.semantic_versions v ON v.asset_id = a.asset_id AND v.status = 'published'
         JOIN web.semantic_scopes us ON us.scope_id = v.usage_scope_id
         WHERE a.asset_id = ANY($1::uuid[])
           AND a.lifecycle = 'active'
           AND a.kind IN ('entity', 'metric')
           AND us.kind <> 'personal'
           AND (os.tenant_id IS NULL OR os.tenant_id = $2)`,
        [input.assetIds, actor.tenantId],
      );
      if (validAssets.rows.length !== new Set(input.assetIds).size) {
        throw new ApplicationError(
          "validation_failed",
          "部分所选资产不可授权（仅支持非个人已发布的组织实体与指标）。",
        );
      }

      // 2. 校验目标部门或成员均属于当前租户
      if (input.mode === "department") {
        const validDepts = await client.query<{ scope_id: string }>(
          `SELECT scope_id FROM web.semantic_scopes
           WHERE scope_id = ANY($1::uuid[]) AND tenant_id = $2 AND kind = 'department' AND status = 'active'`,
          [input.targetIds, actor.tenantId],
        );
        if (validDepts.rows.length !== new Set(input.targetIds).size) {
          throw new ApplicationError("validation_failed", "部分目标部门不属于当前租户或已归档。");
        }
      } else {
        const validMembers = await client.query<{ user_id: string }>(
          `SELECT user_id FROM web.tenant_member
           WHERE user_id = ANY($1::uuid[]) AND tenant_id = $2 AND status = 'active'`,
          [input.targetIds, actor.tenantId],
        );
        if (validMembers.rows.length !== new Set(input.targetIds).size) {
          throw new ApplicationError("validation_failed", "部分目标成员不属于当前租户或已停用。");
        }
      }

      // 3. 在同一事务内逐组合 upsert 授权状态
      let updated = 0;
      const uniqueTargets = [...new Set(input.targetIds)];
      const uniqueAssets = [...new Set(input.assetIds)];
      for (const targetId of uniqueTargets) {
        for (const assetId of uniqueAssets) {
          if (input.mode === "department") {
            await client.query(
              `INSERT INTO web.semantic_asset_grants
                (grant_id, tenant_id, workspace_id, asset_id, target_kind, target_scope_id, target_user_id, active, updated_by)
               VALUES ($1,$2,$3,$4,'department',$5,NULL,$6,$7)
               ON CONFLICT (workspace_id, asset_id, target_scope_id) WHERE target_kind = 'department'
               DO UPDATE SET active = EXCLUDED.active, updated_by = EXCLUDED.updated_by, updated_at = now()`,
              [randomUUID(), actor.tenantId, actor.workspaceId, assetId, targetId, input.active, actor.userId],
            );
          } else {
            await client.query(
              `INSERT INTO web.semantic_asset_grants
                (grant_id, tenant_id, workspace_id, asset_id, target_kind, target_scope_id, target_user_id, active, updated_by)
               VALUES ($1,$2,$3,$4,'member',NULL,$5,$6,$7)
               ON CONFLICT (workspace_id, asset_id, target_user_id) WHERE target_kind = 'member'
               DO UPDATE SET active = EXCLUDED.active, updated_by = EXCLUDED.updated_by, updated_at = now()`,
              [randomUUID(), actor.tenantId, actor.workspaceId, assetId, targetId, input.active, actor.userId],
            );
          }
          updated += 1;
        }
      }
      return { mode: input.mode, active: input.active, updated };
    },
  );
}
