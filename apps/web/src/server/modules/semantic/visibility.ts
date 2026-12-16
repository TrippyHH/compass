import "server-only";
import { randomUUID } from "node:crypto";
import type { Permission } from "../../../contracts/authorization";
import type { SqlClient } from "../../platform/db";
import { ApplicationError } from "../../platform/errors";
import { allowed, effectivePermissions, type CurrentAccess } from "../access/public";
import type {
  ManifestAssetEntry,
  PartitionManifest,
  PinnedReleaseInfo,
  SemanticActorContext,
  SemanticAssetKind,
  SemanticDuty,
  SemanticScopeKind,
  SemanticVersionStatus,
  VisibleAssetRecord,
} from "./types";
import { canonicalHash } from "./types";

type ScopeRow = {
  scope_id: string;
  kind: SemanticScopeKind;
  tenant_id: string | null;
  workspace_id: string | null;
  department_key: string | null;
  owner_user_id: string | null;
  display_name: string;
};

/**
 * 基于真实数据库会话与权限表解析当前主体的语义上下文。
 * 所有租户、工作区、部门、岗位与能力标志均在服务端权威计算，绝不信任客户端声明。
 */
export async function resolveSemanticActor(
  client: SqlClient,
  userId: string,
  tenantId: string,
  workspaceId: string,
): Promise<SemanticActorContext> {
  // 直接通过受管只读事务核验用户状态、租户/工作区有效性及成员权限，不跨模块侵入私有实现
  const userRow = (
    await client.query<{ id: string; status: string; is_platform_admin: boolean }>(
      "SELECT id, status, is_platform_admin FROM web.app_user WHERE id = $1",
      [userId],
    )
  ).rows[0];
  if (!userRow) throw new ApplicationError("not_found", "账号不存在。");
  if (userRow.status !== "active") {
    throw new ApplicationError("forbidden", "当前账号已停用。");
  }
  const tenantInfo = (
    await client.query<{ name: string; timezone: string; status: string; authz_version: string }>(
      "SELECT name, timezone, status, authz_version::text FROM web.tenant WHERE id = $1",
      [tenantId],
    )
  ).rows[0];
  if (!tenantInfo || tenantInfo.status !== "active") {
    throw new ApplicationError("forbidden", "租户不可访问。");
  }
  const workspace = (
    await client.query<{ id: string; tenant_id: string; name: string; status: string }>(
      "SELECT id, tenant_id, name, status FROM web.workspace WHERE tenant_id = $1 AND id = $2",
      [tenantId, workspaceId],
    )
  ).rows[0];
  if (!workspace || workspace.status !== "active") {
    throw new ApplicationError("forbidden", "当前工作空间不可访问。");
  }

  let current: CurrentAccess;
  if (userRow.is_platform_admin) {
    current = {
      tenantId,
      memberId: null,
      role: "admin",
      authzVersion: tenantInfo.authz_version,
      tenantPermissions: [],
      workspacePermissions: new Map(),
    };
  } else {
    const member = (
      await client.query<{
        id: string;
        role_key: "admin" | "member";
        permission_keys: Permission[];
        status: string;
      }>(
        "SELECT id, role_key, permission_keys, status FROM web.tenant_member WHERE tenant_id = $1 AND user_id = $2",
        [tenantId, userId],
      )
    ).rows[0];
    if (!member || member.status !== "active") {
      throw new ApplicationError("forbidden", "当前账号不是该租户的有效成员。");
    }
    const wsRows = await client.query<{ workspace_id: string; permission_keys: Permission[] }>(
      "SELECT workspace_id, permission_keys FROM web.workspace_member WHERE tenant_id = $1 AND tenant_member_id = $2",
      [tenantId, member.id],
    );
    const wsMap = new Map<string, readonly Permission[]>(
      wsRows.rows.map((r) => [r.workspace_id, r.permission_keys || []]),
    );
    if (member.role_key !== "admin" && !wsMap.has(workspaceId)) {
      throw new ApplicationError("forbidden", "当前账号未被授予该工作空间访问权。");
    }
    current = {
      tenantId,
      memberId: member.id,
      role: member.role_key,
      authzVersion: tenantInfo.authz_version,
      tenantPermissions: member.permission_keys || [],
      workspacePermissions: wsMap,
    };
  }

  const perms = new Set(effectivePermissions(current, { tenantId, workspaceId }));
  // 语义目录与分析基础能力：有 module.analysis 或 module.admin.data 的既有活跃成员默认具备只读发现与草稿入口兼容
  const hasAnalysis = allowed(current, "module.analysis", { tenantId, workspaceId });
  const hasAdminData = allowed(current, "module.admin.data", { tenantId, workspaceId });
  if (current.role === "admin" || hasAdminData) {
    perms.add("semantics.read");
    perms.add("semantics.manage");
    perms.add("semantics.draft");
    perms.add("semantics.query");
    perms.add("semantics.approve");
    perms.add("semantics.publish");
  } else if (hasAnalysis) {
    perms.add("semantics.read");
  }

  // 读取本租户内生效的部门/岗位/个人成员归属
  const memRows = await client.query<{ scope_id: string; kind: string; department_key: string | null }>(
    `SELECT m.scope_id, s.kind, s.department_key
     FROM web.semantic_scope_memberships m
     JOIN web.semantic_scopes s ON s.scope_id = m.scope_id
     WHERE m.user_id = $1 AND m.status = 'active' AND s.status = 'active'
       AND (s.tenant_id IS NULL OR s.tenant_id = $2)`,
    [userId, tenantId],
  );
  const memberScopeIds = new Set<string>();
  const departmentKeys: string[] = [];
  for (const row of memRows.rows) {
    memberScopeIds.add(row.scope_id);
    if ((row.kind === "department" || row.kind === "role") && row.department_key) {
      departmentKeys.push(row.department_key);
    }
  }

  // 读取本主体获授的作用域治理职责（维护、分享、业务审批、数据审批、发布）
  const grantRows = await client.query<{ scope_id: string; duty: SemanticDuty }>(
    `SELECT g.scope_id, g.duty
     FROM web.semantic_scope_grants g
     JOIN web.semantic_scopes s ON s.scope_id = g.scope_id
     WHERE g.user_id = $1 AND g.active = true AND s.status = 'active'
       AND (s.tenant_id IS NULL OR s.tenant_id = $2)`,
    [userId, tenantId],
  );
  const dutiesByScope = new Map<string, Set<SemanticDuty>>();
  for (const row of grantRows.rows) {
    let set = dutiesByScope.get(row.scope_id);
    if (!set) {
      set = new Set();
      dutiesByScope.set(row.scope_id, set);
    }
    set.add(row.duty);
  }

  return {
    userId: userRow.id,
    isPlatformAdmin: userRow.is_platform_admin,
    tenantId,
    workspaceId,
    tenantName: tenantInfo.name,
    workspaceName: workspace.name,
    timezone: tenantInfo.timezone || "Asia/Shanghai",
    tenantRole: current.role,
    permissions: perms,
    memberScopeIds,
    departmentKeys: [...new Set(departmentKeys)].sort(),
    dutiesByScope,
  };
}

/** 确保平台/租户/工作区/个人基础作用域行存在（用于新建资产或首次发布时自动懒建）。 */
export async function ensureScope(
  client: SqlClient,
  spec:
    | { kind: "platform" }
    | { kind: "tenant"; tenantId: string; displayName: string }
    | { kind: "workspace"; tenantId: string; workspaceId: string; displayName: string }
    | { kind: "personal"; tenantId: string; ownerUserId: string; displayName: string },
): Promise<string> {
  if (spec.kind === "platform") {
    const found = await client.query<{ scope_id: string }>(
      "SELECT scope_id FROM web.semantic_scopes WHERE kind = 'platform' LIMIT 1",
    );
    if (found.rows[0]) return found.rows[0].scope_id;
    const id = randomUUID();
    await client.query(
      "INSERT INTO web.semantic_scopes (scope_id, kind, display_name) VALUES ($1,'platform','平台全局') ON CONFLICT DO NOTHING",
      [id],
    );
    const reread = await client.query<{ scope_id: string }>(
      "SELECT scope_id FROM web.semantic_scopes WHERE kind = 'platform' LIMIT 1",
    );
    return reread.rows[0].scope_id;
  }
  if (spec.kind === "tenant") {
    const found = await client.query<{ scope_id: string }>(
      "SELECT scope_id FROM web.semantic_scopes WHERE kind = 'tenant' AND tenant_id = $1 LIMIT 1",
      [spec.tenantId],
    );
    if (found.rows[0]) return found.rows[0].scope_id;
    const id = randomUUID();
    await client.query(
      "INSERT INTO web.semantic_scopes (scope_id, kind, tenant_id, display_name) VALUES ($1,'tenant',$2,$3) ON CONFLICT DO NOTHING",
      [id, spec.tenantId, spec.displayName],
    );
    const reread = await client.query<{ scope_id: string }>(
      "SELECT scope_id FROM web.semantic_scopes WHERE kind = 'tenant' AND tenant_id = $1 LIMIT 1",
      [spec.tenantId],
    );
    return reread.rows[0].scope_id;
  }
  if (spec.kind === "workspace") {
    const found = await client.query<{ scope_id: string }>(
      "SELECT scope_id FROM web.semantic_scopes WHERE kind = 'workspace' AND tenant_id = $1 AND workspace_id = $2 LIMIT 1",
      [spec.tenantId, spec.workspaceId],
    );
    if (found.rows[0]) return found.rows[0].scope_id;
    const id = randomUUID();
    await client.query(
      "INSERT INTO web.semantic_scopes (scope_id, kind, tenant_id, workspace_id, display_name) VALUES ($1,'workspace',$2,$3,$4) ON CONFLICT DO NOTHING",
      [id, spec.tenantId, spec.workspaceId, spec.displayName],
    );
    const reread = await client.query<{ scope_id: string }>(
      "SELECT scope_id FROM web.semantic_scopes WHERE kind = 'workspace' AND tenant_id = $1 AND workspace_id = $2 LIMIT 1",
      [spec.tenantId, spec.workspaceId],
    );
    return reread.rows[0].scope_id;
  }
  const found = await client.query<{ scope_id: string }>(
    "SELECT scope_id FROM web.semantic_scopes WHERE kind = 'personal' AND tenant_id = $1 AND owner_user_id = $2 LIMIT 1",
    [spec.tenantId, spec.ownerUserId],
  );
  if (found.rows[0]) return found.rows[0].scope_id;
  const id = randomUUID();
  await client.query(
    "INSERT INTO web.semantic_scopes (scope_id, kind, tenant_id, owner_user_id, display_name) VALUES ($1,'personal',$2,$3,$4) ON CONFLICT DO NOTHING",
    [id, spec.tenantId, spec.ownerUserId, spec.displayName],
  );
  const reread = await client.query<{ scope_id: string }>(
    "SELECT scope_id FROM web.semantic_scopes WHERE kind = 'personal' AND tenant_id = $1 AND owner_user_id = $2 LIMIT 1",
    [spec.tenantId, spec.ownerUserId],
  );
  return reread.rows[0].scope_id;
}

/** 校验主体对指定维护归属作用域是否具备维护权（严格落实 PRD §6.1 边界）。 */
export function canMaintainScope(actor: SemanticActorContext, scope: ScopeRow): boolean {
  if (scope.kind === "platform") {
    return actor.isPlatformAdmin || (actor.dutiesByScope.get(scope.scope_id)?.has("maintain") ?? false);
  }
  if (scope.tenant_id !== actor.tenantId) return false;
  if (scope.kind === "personal") {
    // 个人资产仅本人可维护，租户管理员身份本身不授予修改他人个人资产权限
    return scope.owner_user_id === actor.userId;
  }
  if (scope.kind === "tenant" || scope.kind === "workspace") {
    if (actor.tenantRole === "admin" && actor.permissions.has("semantics.manage")) return true;
    return actor.dutiesByScope.get(scope.scope_id)?.has("maintain") ?? false;
  }
  // 部门/岗位作用域：需要该作用域显式 maintain 职责，或本租户管理员显式管理权（受限于获授范围）
  if (actor.dutiesByScope.get(scope.scope_id)?.has("maintain")) return true;
  return actor.tenantRole === "admin" && actor.permissions.has("semantics.manage");
}

/** 校验主体是否可将某维护归属资产分享给目标使用范围。 */
export function canShareToScope(
  actor: SemanticActorContext,
  ownerScope: ScopeRow,
  usageScope: ScopeRow,
): boolean {
  if (ownerScope.scope_id === usageScope.scope_id) return true;
  if (usageScope.kind === "platform") {
    return actor.isPlatformAdmin;
  }
  if (usageScope.tenant_id !== actor.tenantId) return false;
  if (usageScope.kind === "personal") {
    return usageScope.owner_user_id === actor.userId;
  }
  // 个人资产分享给本租户或部门：需具备 share 职责或管理员权限
  if (ownerScope.kind === "personal") {
    if (ownerScope.owner_user_id !== actor.userId) return false;
    return (
      (actor.dutiesByScope.get(ownerScope.scope_id)?.has("share") ?? false) ||
      actor.tenantRole === "admin"
    );
  }
  // 组织资产分享给本租户/工作区/部门：需要维护权或 share 职责
  return (
    canMaintainScope(actor, ownerScope) &&
    ((actor.dutiesByScope.get(ownerScope.scope_id)?.has("share") ?? false) ||
      actor.tenantRole === "admin" ||
      actor.permissions.has("semantics.manage"))
  );
}

/** 校验主体是否命中某分区的灰度受众名单。 */
function matchesCanaryAudience(actor: SemanticActorContext, audience: Record<string, unknown>): boolean {
  const userIds = Array.isArray(audience.userIds) ? (audience.userIds as string[]) : [];
  if (userIds.includes(actor.userId)) return true;
  const scopeIds = Array.isArray(audience.scopeIds) ? (audience.scopeIds as string[]) : [];
  if (scopeIds.some((id) => actor.memberScopeIds.has(id))) return true;
  const workspaceIds = Array.isArray(audience.workspaceIds)
    ? (audience.workspaceIds as string[])
    : [];
  if (workspaceIds.includes(actor.workspaceId)) return true;
  return false;
}

/**
 * 解析当前主体生效的跨分区发布清单（平台 → 租户 → 工作区），支持稳定版与灰度版自动分流。
 * 当传入 pinnedReleaseIds 时，读取对应历史发布清单并仍叠加实时撤销检查。
 */
export async function resolvePartitionReleases(
  client: SqlClient,
  actor: SemanticActorContext,
  pinnedReleaseIds?: readonly string[],
): Promise<{
  pins: PinnedReleaseInfo[];
  manifestHash: string;
  entriesByAsset: Map<string, { entry: ManifestAssetEntry; partitionScopeId: string; releaseId: string }>;
  revokedReleaseIds: Set<string>;
  revokedBindingIds: Set<string>;
  revokedAssetIds: Set<string>;
  revokedVersionIds: Set<string>;
}> {
  const partitionRows = await client.query<{ scope_id: string; kind: "platform" | "tenant" | "workspace" }>(
    `SELECT scope_id, kind FROM web.semantic_scopes
     WHERE status = 'active' AND (
       kind = 'platform'
       OR (kind = 'tenant' AND tenant_id = $1)
       OR (kind = 'workspace' AND tenant_id = $1 AND workspace_id = $2)
     )
     ORDER BY CASE kind WHEN 'platform' THEN 1 WHEN 'tenant' THEN 2 ELSE 3 END`,
    [actor.tenantId, actor.workspaceId],
  );
  const partitionScopeIds = partitionRows.rows.map((r) => r.scope_id);
  const kindByScope = new Map(partitionRows.rows.map((r) => [r.scope_id, r.kind]));

  // 读取全部相关分区的实时撤销表
  const revokedReleaseIds = new Set<string>();
  const revokedBindingIds = new Set<string>();
  const revokedAssetIds = new Set<string>();
  const revokedVersionIds = new Set<string>();
  if (partitionScopeIds.length > 0) {
    const revRows = await client.query<{ target_kind: string; target_id: string }>(
      `SELECT target_kind, target_id FROM web.semantic_revocation
       WHERE partition_scope_id = ANY($1::uuid[])`,
      [partitionScopeIds],
    );
    for (const r of revRows.rows) {
      if (r.target_kind === "release") revokedReleaseIds.add(r.target_id);
      if (r.target_kind === "binding") revokedBindingIds.add(r.target_id);
      if (r.target_kind === "asset") revokedAssetIds.add(r.target_id);
      if (r.target_kind === "version") revokedVersionIds.add(r.target_id);
    }
  }

  const pins: PinnedReleaseInfo[] = [];
  const entriesByAsset = new Map<
    string,
    { entry: ManifestAssetEntry; partitionScopeId: string; releaseId: string }
  >();

  let selectedReleaseIds: string[] = [];
  if (pinnedReleaseIds && pinnedReleaseIds.length > 0) {
    // 历史固定 Run：按原发布 ID 读取，但仍验证该发布未被显式撤销且属于当前租户/平台分区
    selectedReleaseIds = [...pinnedReleaseIds].filter((id) => !revokedReleaseIds.has(id));
  } else if (partitionScopeIds.length > 0) {
    const headRows = await client.query<{
      partition_scope_id: string;
      stable_release_id: string | null;
      canary_release_id: string | null;
      canary_audience: Record<string, unknown>;
    }>(
      `SELECT partition_scope_id, stable_release_id, canary_release_id, canary_audience
       FROM web.semantic_release_head
       WHERE partition_scope_id = ANY($1::uuid[])`,
      [partitionScopeIds],
    );
    const headByPart = new Map(headRows.rows.map((r) => [r.partition_scope_id, r]));
    for (const partId of partitionScopeIds) {
      const head = headByPart.get(partId);
      if (!head) continue;
      const useCanary =
        head.canary_release_id &&
        !revokedReleaseIds.has(head.canary_release_id) &&
        matchesCanaryAudience(actor, head.canary_audience || {});
      const chosenId = useCanary ? head.canary_release_id : head.stable_release_id;
      if (chosenId && !revokedReleaseIds.has(chosenId)) {
        selectedReleaseIds.push(chosenId);
      }
    }
  }

  if (selectedReleaseIds.length > 0) {
    const relRows = await client.query<{
      release_id: string;
      partition_scope_id: string;
      generation: string;
      channel: "stable" | "canary";
      manifest: PartitionManifest;
      manifest_hash: string;
    }>(
      `SELECT release_id, partition_scope_id, generation, channel, manifest, manifest_hash
       FROM web.semantic_release
       WHERE release_id = ANY($1::uuid[]) AND partition_scope_id = ANY($2::uuid[])`,
      [selectedReleaseIds, partitionScopeIds],
    );
    const relById = new Map(relRows.rows.map((r) => [r.release_id, r]));
    for (const relId of selectedReleaseIds) {
      const rel = relById.get(relId);
      if (!rel) continue;
      const partKind = kindByScope.get(rel.partition_scope_id);
      if (!partKind) continue;
      pins.push({
        partitionScopeId: rel.partition_scope_id,
        partitionKind: partKind,
        releaseId: rel.release_id,
        generation: Number(rel.generation),
        channel: rel.channel,
        manifestHash: rel.manifest_hash,
      });
      const assetsMap = rel.manifest?.assets || {};
      for (const [assetId, entry] of Object.entries(assetsMap)) {
        if (revokedAssetIds.has(assetId) || revokedVersionIds.has(entry.versionId)) continue;
        const prev = entriesByAsset.get(assetId);
        // 平台公共定义允许叠加本工作区本地绑定，但仅在版本 ID 完全一致时合并
        if (prev && prev.entry.versionId === entry.versionId && entry.bindings) {
          entriesByAsset.set(assetId, {
            entry: {
              ...prev.entry,
              bindings: { ...(prev.entry.bindings || {}), ...entry.bindings },
            },
            partitionScopeId: prev.partitionScopeId,
            releaseId: prev.releaseId,
          });
        } else {
          entriesByAsset.set(assetId, {
            entry,
            partitionScopeId: rel.partition_scope_id,
            releaseId: rel.release_id,
          });
        }
      }
    }
  }

  const manifestHash = canonicalHash(
    pins.map((p) => ({
      partitionScopeId: p.partitionScopeId,
      releaseId: p.releaseId,
      manifestHash: p.manifestHash,
    })),
  );
  return {
    pins,
    manifestHash,
    entriesByAsset,
    revokedReleaseIds,
    revokedBindingIds,
    revokedAssetIds,
    revokedVersionIds,
  };
}

/**
 * 计算当前主体对已发布清单中可见语义资产的完整投影（同时校验固定清单版本与当前实时授权）。
 * 用于：Context 注入、Glossary 词表、search_semantics、get_metric_definition、resolve_semantics 与管理目录。
 */
export async function projectVisiblePublishedAssets(
  client: SqlClient,
  actor: SemanticActorContext,
  options: {
    pinnedReleaseIds?: readonly string[];
    kinds?: readonly SemanticAssetKind[];
    domain?: string;
    sharedGlossaryOnly?: boolean;
  } = {},
): Promise<{
  pins: PinnedReleaseInfo[];
  manifestHash: string;
  assets: VisibleAssetRecord[];
}> {
  const pinned = await resolvePartitionReleases(client, actor, options.pinnedReleaseIds);
  // 若提供了历史固定清单，还须叠加读取当前最新生效清单以验证资产/使用范围未被撤销或缩小
  const live =
    options.pinnedReleaseIds && options.pinnedReleaseIds.length > 0
      ? await resolvePartitionReleases(client, actor)
      : pinned;

  const versionIds: string[] = [];
  for (const [assetId, item] of pinned.entriesByAsset.entries()) {
    if (options.kinds && !options.kinds.includes(item.entry.kind)) continue;
    if (options.domain && item.entry.domain !== options.domain) continue;
    if (live.revokedAssetIds.has(assetId) || live.revokedVersionIds.has(item.entry.versionId)) continue;
    versionIds.push(item.entry.versionId);
  }
  if (versionIds.length === 0) {
    return { pins: pinned.pins, manifestHash: pinned.manifestHash, assets: [] };
  }

  // 加载版本、资产、作用域与最新工作区资产授权（semantic_asset_grants）
  const rows = await client.query<{
    asset_id: string;
    version_id: string;
    version_no: number;
    kind: SemanticAssetKind;
    code: string;
    domain: string;
    lifecycle: "draft" | "active" | "archived";
    status: SemanticVersionStatus;
    name: string;
    summary: string;
    unit: string;
    responsible_ref: string;
    owner_scope_id: string;
    owner_scope_kind: SemanticScopeKind;
    owner_tenant_id: string | null;
    owner_workspace_id: string | null;
    owner_dept_key: string | null;
    owner_user_id: string | null;
    owner_scope_name: string;
    usage_scope_id: string;
    usage_scope_kind: SemanticScopeKind;
    usage_tenant_id: string | null;
    usage_workspace_id: string | null;
    usage_dept_key: string | null;
    usage_user_id: string | null;
    usage_scope_name: string;
    source_id: string | null;
    source_location: string;
    definition: Record<string, unknown>;
    content_hash: string;
    validation_summary: Record<string, unknown>;
    created_by: string;
    edited_by: string;
    open_draft_id: string | null;
  }>(
    `SELECT
       a.asset_id, v.version_id, v.version_no, a.kind, a.code, a.domain, a.lifecycle, v.status,
       v.name, v.summary, v.unit, v.responsible_ref,
       a.owner_scope_id, os.kind AS owner_scope_kind, os.tenant_id AS owner_tenant_id,
       os.workspace_id AS owner_workspace_id, os.department_key AS owner_dept_key,
       os.owner_user_id AS owner_user_id, os.display_name AS owner_scope_name,
       v.usage_scope_id, us.kind AS usage_scope_kind, us.tenant_id AS usage_tenant_id,
       us.workspace_id AS usage_workspace_id, us.department_key AS usage_dept_key,
       us.owner_user_id AS usage_user_id, us.display_name AS usage_scope_name,
       v.source_id, v.source_location, v.definition, v.content_hash, v.validation_summary,
       a.created_by, v.edited_by, a.open_draft_id
     FROM web.semantic_versions v
     JOIN web.semantic_assets a ON a.asset_id = v.asset_id
     JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
     JOIN web.semantic_scopes us ON us.scope_id = v.usage_scope_id
     WHERE v.version_id = ANY($1::uuid[]) AND a.lifecycle = 'active'`,
    [versionIds],
  );

  // 加载工作区级显式资产授权（支持部门级/成员级授予及显式撤销）
  const assetIds = rows.rows.map((r) => r.asset_id);
  const grantRows = await client.query<{
    asset_id: string;
    target_kind: "department" | "member";
    target_scope_id: string | null;
    target_user_id: string | null;
    active: boolean;
  }>(
    `SELECT asset_id, target_kind, target_scope_id, target_user_id, active
     FROM web.semantic_asset_grants
     WHERE workspace_id = $1 AND asset_id = ANY($2::uuid[])`,
    [actor.workspaceId, assetIds],
  );
  const grantsByAsset = new Map<
    string,
    { memberActive?: boolean; deptGrants: Map<string, boolean> }
  >();
  for (const g of grantRows.rows) {
    let entry = grantsByAsset.get(g.asset_id);
    if (!entry) {
      entry = { deptGrants: new Map() };
      grantsByAsset.set(g.asset_id, entry);
    }
    if (g.target_kind === "member" && g.target_user_id === actor.userId) {
      entry.memberActive = g.active;
    } else if (g.target_kind === "department" && g.target_scope_id) {
      entry.deptGrants.set(g.target_scope_id, g.active);
    }
  }

  // 加载当前版本别名
  const aliasRows = await client.query<{
    source_version_id: string;
    alias_text: string;
    normalized_text: string;
    alias_kind: string;
  }>(
    `SELECT source_version_id, alias_text, normalized_text, alias_kind
     FROM web.semantic_aliases
     WHERE source_version_id = ANY($1::uuid[])
     ORDER BY CASE alias_kind WHEN 'preferred' THEN 1 WHEN 'synonym' THEN 2 ELSE 3 END, alias_text`,
    [versionIds],
  );
  const aliasesByVersion = new Map<string, { text: string; normalized: string; kind: string }[]>();
  for (const al of aliasRows.rows) {
    let list = aliasesByVersion.get(al.source_version_id);
    if (!list) {
      list = [];
      aliasesByVersion.set(al.source_version_id, list);
    }
    list.push({ text: al.alias_text, normalized: al.normalized_text, kind: al.alias_kind });
  }

  // 加载本工作区已发布的本地执行绑定（同时核验未被撤销）
  const bindRows = await client.query<{
    binding_id: string;
    version_id: string;
    target_hash: string;
  }>(
    `SELECT binding_id, version_id, target_hash
     FROM web.execution_bindings
     WHERE workspace_id = $1 AND version_id = ANY($2::uuid[]) AND status = 'published'`,
    [actor.workspaceId, versionIds],
  );
  const publishedBindingByVersion = new Map<string, { bindingId: string; targetHash: string }>();
  for (const b of bindRows.rows) {
    if (!live.revokedBindingIds.has(b.binding_id)) {
      publishedBindingByVersion.set(b.version_id, {
        bindingId: b.binding_id,
        targetHash: b.target_hash,
      });
    }
  }

  // 若历史 Run 固定了旧版本，但当前最新版本已缩小使用范围，检查当前最新版本的 usage_scope_id 与工作区限制
  const liveVersionIds = [...live.entriesByAsset.values()].map((x) => x.entry.versionId);
  const liveUsageByAsset = new Map<
    string,
    {
      kind: SemanticScopeKind;
      scopeId: string;
      ownerUserId: string | null;
      workspaceId: string | null;
    }
  >();
  if (options.pinnedReleaseIds && options.pinnedReleaseIds.length > 0 && liveVersionIds.length > 0) {
    const liveRows = await client.query<{
      asset_id: string;
      usage_scope_id: string;
      usage_kind: SemanticScopeKind;
      owner_user_id: string | null;
      workspace_id: string | null;
    }>(
      `SELECT v.asset_id, v.usage_scope_id, us.kind AS usage_kind, us.owner_user_id, us.workspace_id
       FROM web.semantic_versions v
       JOIN web.semantic_scopes us ON us.scope_id = v.usage_scope_id
       WHERE v.version_id = ANY($1::uuid[])`,
      [liveVersionIds],
    );
    for (const r of liveRows.rows) {
      liveUsageByAsset.set(r.asset_id, {
        kind: r.usage_kind,
        scopeId: r.usage_scope_id,
        ownerUserId: r.owner_user_id,
        workspaceId: r.workspace_id,
      });
    }
  }

  const result: VisibleAssetRecord[] = [];
  for (const row of rows.rows) {
    // 严格隔离跨租户与跨工作区资产
    if (row.usage_tenant_id && row.usage_tenant_id !== actor.tenantId) continue;
    if (row.usage_workspace_id && row.usage_workspace_id !== actor.workspaceId) continue;

    // 仅共享词表模式：只返回非个人术语
    if (options.sharedGlossaryOnly) {
      if (row.kind !== "term" || row.usage_scope_kind === "personal") continue;
    }

    const ownerScope: ScopeRow = {
      scope_id: row.owner_scope_id,
      kind: row.owner_scope_kind,
      tenant_id: row.owner_tenant_id,
      workspace_id: row.owner_workspace_id,
      department_key: row.owner_dept_key,
      owner_user_id: row.owner_user_id,
      display_name: row.owner_scope_name,
    };
    const maintain = canMaintainScope(actor, ownerScope);

    // 实时校验历史 Run 固定资产在最新生效版本下是否被缩小使用范围、切走工作区或移出清单
    if (options.pinnedReleaseIds && options.pinnedReleaseIds.length > 0) {
      const liveUsage = liveUsageByAsset.get(row.asset_id);
      if (!liveUsage) continue;
      if (liveUsage.workspaceId && liveUsage.workspaceId !== actor.workspaceId) continue;
      if (liveUsage.kind === "personal" && liveUsage.ownerUserId !== actor.userId) continue;
      if ((liveUsage.kind === "department" || liveUsage.kind === "role") && !maintain) {
        const assetGrants = grantsByAsset.get(row.asset_id);
        if (assetGrants?.memberActive === false) continue;
        const ownDeptAllowed =
          actor.memberScopeIds.has(liveUsage.scopeId) &&
          assetGrants?.deptGrants.get(liveUsage.scopeId) !== false;
        const explicitlyGranted =
          assetGrants?.memberActive === true ||
          [...(assetGrants?.deptGrants.entries() || [])].some(
            ([sid, active]) => sid !== liveUsage.scopeId && active && actor.memberScopeIds.has(sid),
          );
        if (!ownDeptAllowed && !explicitlyGranted) continue;
      }
    }

    // 核对当前主体可见性规则（PRD §6.1 & TECH_DESIGN §2.2）
    const assetGrants = grantsByAsset.get(row.asset_id);
    let visible = false;
    if (row.usage_scope_kind === "personal") {
      visible = row.usage_user_id === actor.userId;
    } else if (row.kind === "term") {
      // 共享已发布术语在平台/租户/工作区及匹配部门范围内进入上下文
      if (
        row.usage_scope_kind === "platform" ||
        row.usage_scope_kind === "tenant" ||
        row.usage_scope_kind === "workspace"
      ) {
        visible = true;
      } else {
        visible = actor.memberScopeIds.has(row.usage_scope_id) || maintain;
      }
    } else {
      // 实体与指标：优先核对显式成员授权/撤销，再核对部门授权/撤销与默认范围
      if (assetGrants?.memberActive === false) {
        visible = false;
      } else if (assetGrants?.memberActive === true) {
        visible = true;
      } else if (
        row.usage_scope_kind === "platform" ||
        row.usage_scope_kind === "tenant" ||
        row.usage_scope_kind === "workspace"
      ) {
        visible = true;
      } else if (row.usage_scope_kind === "department" || row.usage_scope_kind === "role") {
        // 部门发布范围自带本部门使用权，但可被语义资产授权显式撤销；其他部门授权分别生效
        const ownDeptExplicit = assetGrants?.deptGrants.get(row.usage_scope_id);
        const ownDeptAllowed = actor.memberScopeIds.has(row.usage_scope_id) && ownDeptExplicit !== false;
        const otherDeptAllowed = [...(assetGrants?.deptGrants.entries() || [])].some(
          ([sid, active]) => sid !== row.usage_scope_id && active && actor.memberScopeIds.has(sid),
        );
        visible = ownDeptAllowed || otherDeptAllowed || (actor.tenantRole === "admin" && maintain);
      }
    }
    if (!visible) continue;

    const pinEntry = pinned.entriesByAsset.get(row.asset_id);
    const manifestBinding = pinEntry?.entry.bindings?.[actor.workspaceId];
    const publishedLiveBinding = publishedBindingByVersion.get(row.version_id) || null;
    // 清单中引用的绑定须仍处于 published 且未被撤销（杜绝被改为 revoked 后仍通过 manifest 放行）
    const effectiveBinding =
      manifestBinding &&
      !live.revokedBindingIds.has(manifestBinding.bindingId) &&
      publishedLiveBinding?.bindingId === manifestBinding.bindingId
        ? manifestBinding
        : publishedLiveBinding;

    result.push({
      assetId: row.asset_id,
      versionId: row.version_id,
      versionNo: row.version_no,
      kind: row.kind,
      code: row.code,
      domain: row.domain,
      lifecycle: row.lifecycle,
      status: row.status,
      name: row.name,
      summary: row.summary,
      unit: row.unit,
      responsibleRef: row.responsible_ref,
      ownerScopeId: row.owner_scope_id,
      ownerScopeKind: row.owner_scope_kind,
      ownerScopeName: row.owner_scope_name,
      usageScopeId: row.usage_scope_id,
      usageScopeKind: row.usage_scope_kind,
      usageScopeName: row.usage_scope_name,
      sourceId: row.source_id,
      sourceLocation: row.source_location,
      definition: row.definition || {},
      contentHash: row.content_hash,
      validationSummary: row.validation_summary || {},
      createdBy: row.created_by,
      editedBy: row.edited_by,
      openDraftId: row.open_draft_id,
      aliases: aliasesByVersion.get(row.version_id) || [],
      publishedBindingId: effectiveBinding?.bindingId ?? null,
      publishedBindingHash: effectiveBinding?.targetHash ?? null,
      canMaintain: maintain,
      canQuery:
        row.kind === "metric" &&
        actor.permissions.has("semantics.query") &&
        effectiveBinding !== null,
      partitionScopeId: pinEntry?.partitionScopeId ?? null,
      releaseId: pinEntry?.releaseId ?? null,
    });
  }

  result.sort((a, b) => a.code.localeCompare(b.code));
  return { pins: pinned.pins, manifestHash: pinned.manifestHash, assets: result };
}
