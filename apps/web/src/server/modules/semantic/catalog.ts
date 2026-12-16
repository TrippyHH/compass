import "server-only";
import { randomUUID } from "node:crypto";
import type { SqlClient } from "../../platform/db";
import { ApplicationError } from "../../platform/errors";
import type {
  PartitionManifest,
  ReviewFinding,
  SemanticActorContext,
  SemanticAssetKind,
  SemanticDuty,
  SemanticScopeKind,
} from "./types";
import { canonicalHash, normalizeAlias, sha256Hex } from "./types";
import { canMaintainScope, canShareToScope, ensureScope } from "./visibility";

type ScopeRecord = {
  scope_id: string;
  kind: SemanticScopeKind;
  tenant_id: string | null;
  workspace_id: string | null;
  department_key: string | null;
  owner_user_id: string | null;
  display_name: string;
};

/** 按操作者、工作区与请求键校验语义写操作幂等性；同键同摘要返回既有回执，同键异摘要报 409。 */
export async function checkOrStoreIdempotentEvent<T extends Record<string, unknown>>(
  client: SqlClient,
  actor: SemanticActorContext,
  requestKey: string,
  action: string,
  inputPayload: unknown,
  work: () => Promise<T>,
): Promise<T> {
  const inputHash = canonicalHash(inputPayload);
  const existing = await client.query<{ input_hash: string; receipt: T }>(
    `SELECT input_hash, receipt FROM web.semantic_event
     WHERE actor_user_id = $1 AND workspace_id = $2 AND request_key = $3`,
    [actor.userId, actor.workspaceId, requestKey],
  );
  if (existing.rows[0]) {
    if (existing.rows[0].input_hash !== inputHash) {
      throw new ApplicationError("conflict", "相同请求键对应的输入内容已变更，请使用新请求键重试。");
    }
    return existing.rows[0].receipt;
  }
  const receipt = await work();
  await client.query(
    `INSERT INTO web.semantic_event
      (event_id, actor_user_id, tenant_id, workspace_id, request_key, action, input_hash, receipt)
     VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb)`,
    [
      randomUUID(),
      actor.userId,
      actor.tenantId,
      actor.workspaceId,
      requestKey,
      action,
      inputHash,
      JSON.stringify(receipt),
    ],
  );
  return receipt;
}

/** 根据维护归属作用域确定对应的发布分区（平台资产入平台分区，其余入本租户分区）。 */
export async function resolvePartitionForScope(
  client: SqlClient,
  actor: SemanticActorContext,
  ownerScope: ScopeRecord,
): Promise<string> {
  if (ownerScope.kind === "platform") {
    return ensureScope(client, { kind: "platform" });
  }
  return ensureScope(client, {
    kind: "tenant",
    tenantId: actor.tenantId,
    displayName: `${actor.tenantName}（租户公共）`,
  });
}

/**
 * 原子更新分区稳定清单（同时向已有灰度清单同步同一定义版本，保留灰度通道内其他条目，遵循 TECH_DESIGN §4.1）。
 */
export async function updatePartitionDefinition(
  client: SqlClient,
  partitionScopeId: string,
  actorUserId: string,
  updater: (assets: Record<string, PartitionManifest["assets"][string]>) => void,
  note: string,
): Promise<{ releaseId: string; generation: number; manifestHash: string }> {
  await client.query(
    `INSERT INTO web.semantic_release_head (partition_scope_id, generation)
     VALUES ($1, 0) ON CONFLICT (partition_scope_id) DO NOTHING`,
    [partitionScopeId],
  );
  const headRes = await client.query<{
    stable_release_id: string | null;
    canary_release_id: string | null;
    canary_audience: Record<string, unknown>;
    generation: string;
  }>(
    `SELECT stable_release_id, canary_release_id, canary_audience, generation
     FROM web.semantic_release_head
     WHERE partition_scope_id = $1 FOR UPDATE`,
    [partitionScopeId],
  );
  const head = headRes.rows[0];
  let currentAssets: Record<string, PartitionManifest["assets"][string]> = {};
  if (head.stable_release_id) {
    const prev = await client.query<{ manifest: PartitionManifest }>(
      "SELECT manifest FROM web.semantic_release WHERE release_id = $1",
      [head.stable_release_id],
    );
    currentAssets = { ...(prev.rows[0]?.manifest?.assets || {}) };
  }
  updater(currentAssets);

  let nextGen = Number(head.generation) + 1;
  const stableManifest: PartitionManifest = { schemaVersion: 1, assets: currentAssets };
  const stableHash = canonicalHash(stableManifest);
  const stableReleaseId = randomUUID();
  await client.query(
    `INSERT INTO web.semantic_release
      (release_id, partition_scope_id, generation, channel, parent_release_id, manifest, manifest_hash, audience, note, published_by)
     VALUES ($1,$2,$3,'stable',$4,$5::jsonb,$6,'{"kind":"all"}'::jsonb,$7,$8)`,
    [
      stableReleaseId,
      partitionScopeId,
      nextGen,
      head.stable_release_id,
      JSON.stringify(stableManifest),
      stableHash,
      note,
      actorUserId,
    ],
  );

  let nextCanaryId = head.canary_release_id;
  if (head.canary_release_id) {
    const prevCanary = await client.query<{ manifest: PartitionManifest }>(
      "SELECT manifest FROM web.semantic_release WHERE release_id = $1",
      [head.canary_release_id],
    );
    const canaryAssets = { ...(prevCanary.rows[0]?.manifest?.assets || {}) };
    updater(canaryAssets);
    nextGen += 1;
    const canaryManifest: PartitionManifest = { schemaVersion: 1, assets: canaryAssets };
    const canaryHash = canonicalHash(canaryManifest);
    nextCanaryId = randomUUID();
    await client.query(
      `INSERT INTO web.semantic_release
        (release_id, partition_scope_id, generation, channel, parent_release_id, manifest, manifest_hash, audience, note, published_by)
       VALUES ($1,$2,$3,'canary',$4,$5::jsonb,$6,$7::jsonb,$8,$9)`,
      [
        nextCanaryId,
        partitionScopeId,
        nextGen,
        head.canary_release_id,
        JSON.stringify(canaryManifest),
        canaryHash,
        JSON.stringify(head.canary_audience || {}),
        `${note}（同步灰度通道）`,
        actorUserId,
      ],
    );
  }

  await client.query(
    `UPDATE web.semantic_release_head
     SET stable_release_id = $2, canary_release_id = $3, generation = $4, updated_at = now()
     WHERE partition_scope_id = $1`,
    [partitionScopeId, stableReleaseId, nextCanaryId, nextGen],
  );
  return { releaseId: stableReleaseId, generation: nextGen, manifestHash: stableHash };
}

/** 校验资产定义结构完整性（字段必填、指标粒度/时间、关系环检测），返回阻断错误与提示。 */
export async function validateDefinitionStructure(
  client: SqlClient,
  input: {
    assetId?: string;
    kind: SemanticAssetKind;
    code: string;
    name: string;
    domain: string;
    unit?: string;
    definition: Record<string, unknown>;
    relations?: readonly { targetAssetId: string; role: string }[];
  },
): Promise<ReviewFinding[]> {
  const findings: ReviewFinding[] = [];
  if (!/^[a-z][a-z0-9_.-]{1,119}$/.test(input.code)) {
    findings.push({
      severity: "error",
      code: "invalid_code",
      field: "code",
      message: "业务键必须以小写字母开头，仅含小写字母、数字、点、横杠或下划线（2–120 字符）。",
    });
  }
  if (!input.name.trim()) {
    findings.push({
      severity: "error",
      code: "missing_name",
      field: "name",
      message: "显示名称不能为空。",
    });
  }
  if (input.kind === "metric") {
    const def = input.definition;
    if (typeof def.formula !== "string" || !def.formula.trim()) {
      findings.push({
        severity: "error",
        code: "missing_formula",
        field: "definition.formula",
        message: "指标定义必须填写计算公式（formula）。",
      });
    }
    if (typeof def.grain !== "string" || !def.grain.trim()) {
      findings.push({
        severity: "error",
        code: "missing_grain",
        field: "definition.grain",
        message: "指标定义必须声明事实粒度（grain）。",
      });
    }
    if (typeof def.eventTimeField !== "string" || !def.eventTimeField.trim()) {
      findings.push({
        severity: "error",
        code: "missing_event_time",
        field: "definition.eventTimeField",
        message: "指标定义必须声明业务归期时间字段（eventTimeField）。",
      });
    }
    if (!input.unit || !input.unit.trim()) {
      findings.push({
        severity: "error",
        code: "missing_unit",
        field: "unit",
        message: "指标定义必须声明计量单位（unit）。",
      });
    }
  } else if (input.kind === "entity") {
    const def = input.definition;
    if (typeof def.table !== "string" || !def.table.trim()) {
      findings.push({
        severity: "error",
        code: "missing_table",
        field: "definition.table",
        message: "实体定义必须声明映射表名（table）。",
      });
    }
    if (typeof def.grain !== "string" || !def.grain.trim()) {
      findings.push({
        severity: "error",
        code: "missing_grain",
        field: "definition.grain",
        message: "实体定义必须声明物理粒度（grain）。",
      });
    }
  }

  // 检查关系目标存在性与依赖环（depends_on / derived_from）
  if (input.relations && input.relations.length > 0) {
    const targetIds = [...new Set(input.relations.map((r) => r.targetAssetId))];
    const existing = await client.query<{ asset_id: string; lifecycle: string }>(
      "SELECT asset_id, lifecycle FROM web.semantic_assets WHERE asset_id = ANY($1::uuid[])",
      [targetIds],
    );
    const existingMap = new Map(existing.rows.map((r) => [r.asset_id, r.lifecycle]));
    for (const rel of input.relations) {
      if (!existingMap.has(rel.targetAssetId) || existingMap.get(rel.targetAssetId) === "archived") {
        findings.push({
          severity: "error",
          code: "unknown_relation_target",
          field: "relations",
          message: `关联目标资产 ${rel.targetAssetId} 不存在或已归档。`,
        });
      }
      if (input.assetId && rel.targetAssetId === input.assetId && rel.role === "depends_on") {
        findings.push({
          severity: "error",
          code: "circular_dependency",
          field: "relations",
          message: "指标不能直接依赖自身形成循环依赖。",
        });
      }
    }
    // 沿 depends_on 图做有界 BFS 检测间接循环依赖
    if (input.assetId) {
      const frontier = input.relations
        .filter((r) => r.role === "depends_on")
        .map((r) => r.targetAssetId);
      const visited = new Set<string>(frontier);
      while (frontier.length > 0) {
        const batch = frontier.splice(0, 20);
        const nextRows = await client.query<{ target_asset_id: string }>(
          `SELECT DISTINCT r.target_asset_id
           FROM web.semantic_relations r
           JOIN web.semantic_versions v ON v.version_id = r.source_version_id
           WHERE v.asset_id = ANY($1::uuid[])
             AND v.status IN ('published', 'approved', 'draft')
             AND r.relation_role = 'depends_on'`,
          [batch],
        );
        for (const nr of nextRows.rows) {
          if (nr.target_asset_id === input.assetId) {
            findings.push({
              severity: "error",
              code: "circular_dependency",
              field: "relations",
              message: "检测到指标间存在间接循环依赖，禁止保存或发布。",
            });
            frontier.length = 0;
            break;
          }
          if (!visited.has(nr.target_asset_id)) {
            visited.add(nr.target_asset_id);
            frontier.push(nr.target_asset_id);
          }
        }
      }
    }
  }
  return findings;
}

/** 读取管理台三类资产完整目录（含可见已发布资产与本人/获授维护权的草稿资产）。 */
export async function listCatalogAssets(
  client: SqlClient,
  actor: SemanticActorContext,
  filters: {
    kind?: SemanticAssetKind;
    domain?: string;
    ownerScopeId?: string;
    status?: string;
    q?: string;
  } = {},
) {
  const rows = await client.query<{
    asset_id: string;
    kind: SemanticAssetKind;
    code: string;
    domain: string;
    lifecycle: "draft" | "active" | "archived";
    open_draft_id: string | null;
    created_by: string;
    owner_scope_id: string;
    owner_scope_kind: SemanticScopeKind;
    owner_tenant_id: string | null;
    owner_workspace_id: string | null;
    owner_dept_key: string | null;
    owner_user_id: string | null;
    owner_scope_name: string;
    version_id: string;
    version_no: number;
    name: string;
    summary: string;
    unit: string;
    responsible_ref: string;
    status: string;
    content_hash: string;
    usage_scope_id: string;
    usage_scope_kind: SemanticScopeKind;
    usage_tenant_id: string | null;
    usage_workspace_id: string | null;
    usage_user_id: string | null;
    usage_scope_name: string;
    edited_by: string;
    updated_at: string;
    published_binding_count: string;
    candidate_binding_count: string;
  }>(
    `SELECT DISTINCT ON (a.asset_id)
       a.asset_id, a.kind, a.code, a.domain, a.lifecycle, a.open_draft_id, a.created_by,
       a.owner_scope_id, os.kind AS owner_scope_kind, os.tenant_id AS owner_tenant_id,
       os.workspace_id AS owner_workspace_id, os.department_key AS owner_dept_key,
       os.owner_user_id AS owner_user_id, os.display_name AS owner_scope_name,
       v.version_id, v.version_no, v.name, v.summary, v.unit, v.responsible_ref,
       v.status, v.content_hash,
       v.usage_scope_id, us.kind AS usage_scope_kind, us.tenant_id AS usage_tenant_id,
       us.workspace_id AS usage_workspace_id, us.owner_user_id AS usage_user_id,
       us.display_name AS usage_scope_name,
       v.edited_by, a.updated_at,
       (SELECT count(*) FROM web.execution_bindings b
        WHERE b.version_id = v.version_id AND b.workspace_id = $2 AND b.status = 'published') AS published_binding_count,
       (SELECT count(*) FROM web.execution_bindings b
        WHERE b.version_id = v.version_id AND b.workspace_id = $2 AND b.status IN ('candidate','trial_passed','approved')) AS candidate_binding_count
     FROM web.semantic_assets a
     JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
     JOIN web.semantic_versions v ON v.asset_id = a.asset_id
     JOIN web.semantic_scopes us ON us.scope_id = v.usage_scope_id
     WHERE (os.tenant_id IS NULL OR os.tenant_id = $1)
       AND (os.workspace_id IS NULL OR os.workspace_id = $2)
       AND ($3::text IS NULL OR a.kind = $3)
       AND ($4::text IS NULL OR a.domain = $4)
       AND ($5::uuid IS NULL OR a.owner_scope_id = $5)
     ORDER BY a.asset_id, v.version_no DESC`,
    [
      actor.tenantId,
      actor.workspaceId,
      filters.kind ?? null,
      filters.domain ?? null,
      filters.ownerScopeId ?? null,
    ],
  );

  // 加载工作区显式资产授权用于判断目录可见性
  const assetIds = rows.rows.map((r) => r.asset_id);
  const grantMap = new Map<string, { memberActive?: boolean; deptGrants: Map<string, boolean> }>();
  if (assetIds.length > 0) {
    const gr = await client.query<{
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
    for (const g of gr.rows) {
      let item = grantMap.get(g.asset_id);
      if (!item) {
        item = { deptGrants: new Map() };
        grantMap.set(g.asset_id, item);
      }
      if (g.target_kind === "member" && g.target_user_id === actor.userId) {
        item.memberActive = g.active;
      } else if (g.target_kind === "department" && g.target_scope_id) {
        item.deptGrants.set(g.target_scope_id, g.active);
      }
    }
  }

  const qNorm = filters.q ? filters.q.trim().toLowerCase() : "";
  const items = [];
  for (const row of rows.rows) {
    const ownerScope: ScopeRecord = {
      scope_id: row.owner_scope_id,
      kind: row.owner_scope_kind,
      tenant_id: row.owner_tenant_id,
      workspace_id: row.owner_workspace_id,
      department_key: row.owner_dept_key,
      owner_user_id: row.owner_user_id,
      display_name: row.owner_scope_name,
    };
    const maintain = canMaintainScope(actor, ownerScope);

    // 未送审草稿仅维护者本人可见（严禁向管理员/审批人泄露他人私有草稿）；已送审版本才对审批人可见
    if (row.lifecycle === "draft" || row.status === "draft") {
      if (row.status === "draft") {
        if (!maintain) continue;
      } else if (!maintain && !actor.permissions.has("semantics.approve")) {
        continue;
      }
    } else if (row.lifecycle === "archived") {
      if (filters.status !== "archived") continue;
      if (!maintain) continue;
    } else {
      // active 已发布资产按使用范围与资产授权裁剪
      if (row.usage_scope_kind === "personal" && row.usage_user_id !== actor.userId && !maintain) {
        continue;
      }
      if (
        (row.usage_scope_kind === "department" || row.usage_scope_kind === "role") &&
        !maintain &&
        row.kind !== "term"
      ) {
        const g = grantMap.get(row.asset_id);
        if (g?.memberActive === false) continue;
        const ownAllowed = actor.memberScopeIds.has(row.usage_scope_id) && g?.deptGrants.get(row.usage_scope_id) !== false;
        const extraAllowed =
          g?.memberActive === true ||
          [...(g?.deptGrants.entries() || [])].some(
            ([sid, active]) => active && actor.memberScopeIds.has(sid),
          );
        if (!ownAllowed && !extraAllowed) continue;
      }
    }

    if (filters.status && filters.status !== "all") {
      if (filters.status === "archived" && row.lifecycle !== "archived") continue;
      if (filters.status === "published" && row.status !== "published") continue;
      if (filters.status === "draft" && row.status !== "draft") continue;
      if (
        !["archived", "published", "draft"].includes(filters.status) &&
        row.status !== filters.status
      )
        continue;
    }

    if (qNorm) {
      const hay = `${row.name} ${row.code} ${row.summary} ${row.domain}`.toLowerCase();
      if (!hay.includes(qNorm)) continue;
    }

    items.push({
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
      contentHash: row.content_hash,
      createdBy: row.created_by,
      editedBy: row.edited_by,
      openDraftId: row.open_draft_id,
      updatedAt: row.updated_at,
      canMaintain: maintain,
      hasPublishedBinding: Number(row.published_binding_count) > 0,
      candidateBindingCount: Number(row.candidate_binding_count),
    });
  }

  return { items, total: items.length };
}

/** 读取单个语义资产详情（含版本历史、别名、出向/入向可见关联与工作区执行绑定）。 */
export async function getAssetDetail(
  client: SqlClient,
  actor: SemanticActorContext,
  assetId: string,
) {
  const assetRow = await client.query<{
    asset_id: string;
    kind: SemanticAssetKind;
    code: string;
    domain: string;
    lifecycle: "draft" | "active" | "archived";
    open_draft_id: string | null;
    created_by: string;
    created_at: string;
    updated_at: string;
    owner_scope_id: string;
    owner_scope_kind: SemanticScopeKind;
    owner_tenant_id: string | null;
    owner_workspace_id: string | null;
    owner_dept_key: string | null;
    owner_user_id: string | null;
    owner_scope_name: string;
  }>(
    `SELECT a.*, os.kind AS owner_scope_kind, os.tenant_id AS owner_tenant_id,
            os.workspace_id AS owner_workspace_id, os.department_key AS owner_dept_key,
            os.owner_user_id AS owner_user_id, os.display_name AS owner_scope_name
     FROM web.semantic_assets a
     JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
     WHERE a.asset_id = $1`,
    [assetId],
  );
  const asset = assetRow.rows[0];
  if (!asset) throw new ApplicationError("not_found", "语义资产不存在。");
  if (asset.owner_tenant_id && asset.owner_tenant_id !== actor.tenantId) {
    throw new ApplicationError("not_found", "语义资产不存在。");
  }

  const ownerScope: ScopeRecord = {
    scope_id: asset.owner_scope_id,
    kind: asset.owner_scope_kind,
    tenant_id: asset.owner_tenant_id,
    workspace_id: asset.owner_workspace_id,
    department_key: asset.owner_dept_key,
    owner_user_id: asset.owner_user_id,
    display_name: asset.owner_scope_name,
  };
  const maintain = canMaintainScope(actor, ownerScope);

  const versions = await client.query<{
    version_id: string;
    version_no: number;
    parent_version_id: string | null;
    draft_id: string | null;
    usage_scope_id: string;
    usage_scope_kind: SemanticScopeKind;
    usage_scope_name: string;
    usage_user_id: string | null;
    usage_workspace_id: string | null;
    source_id: string | null;
    source_location: string;
    name: string;
    summary: string;
    unit: string;
    responsible_ref: string;
    definition: Record<string, unknown>;
    content_hash: string;
    validation_summary: Record<string, unknown>;
    status: string;
    edited_by: string;
    created_at: string;
  }>(
    `SELECT v.*, us.kind AS usage_scope_kind, us.display_name AS usage_scope_name,
            us.owner_user_id AS usage_user_id, us.workspace_id AS usage_workspace_id
     FROM web.semantic_versions v
     JOIN web.semantic_scopes us ON us.scope_id = v.usage_scope_id
     WHERE v.asset_id = $1
     ORDER BY v.version_no DESC`,
    [assetId],
  );
  // 加载当前工作区资产显式授权/撤销表，确保详情与列表遵循同一可见性边界
  const detailGrantRows = await client.query<{
    target_kind: "department" | "member";
    target_scope_id: string | null;
    target_user_id: string | null;
    active: boolean;
  }>(
    `SELECT target_kind, target_scope_id, target_user_id, active
     FROM web.semantic_asset_grants
     WHERE workspace_id = $1 AND asset_id = $2`,
    [actor.workspaceId, assetId],
  );
  let detailMemberActive: boolean | undefined;
  const detailDeptGrants = new Map<string, boolean>();
  for (const g of detailGrantRows.rows) {
    if (g.target_kind === "member" && g.target_user_id === actor.userId) detailMemberActive = g.active;
    if (g.target_kind === "department" && g.target_scope_id) {
      detailDeptGrants.set(g.target_scope_id, g.active);
    }
  }

  // 个人草稿与未发布草稿仅维护者可见；已发布部门资产强制核验成员归属与显式资产授权/撤回
  const visibleVersions = versions.rows.filter((v) => {
    if (v.status === "published" || v.status === "superseded") {
      if (v.usage_workspace_id && v.usage_workspace_id !== actor.workspaceId && !maintain) {
        return false;
      }
      if (v.usage_scope_kind === "personal") {
        return v.usage_user_id === actor.userId || maintain;
      }
      if (
        (v.usage_scope_kind === "department" || v.usage_scope_kind === "role") &&
        !maintain &&
        asset.kind !== "term"
      ) {
        if (detailMemberActive === false) return false;
        const ownAllowed =
          actor.memberScopeIds.has(v.usage_scope_id) && detailDeptGrants.get(v.usage_scope_id) !== false;
        const extraAllowed =
          detailMemberActive === true ||
          [...detailDeptGrants.entries()].some(([sid, active]) => active && actor.memberScopeIds.has(sid));
        return ownAllowed || extraAllowed;
      }
      return true;
    }
    if (v.status === "draft") return maintain;
    return maintain || actor.permissions.has("semantics.approve");
  });
  if (visibleVersions.length === 0) {
    throw new ApplicationError("not_found", "当前身份无权访问该语义资产。");
  }

  const latest = visibleVersions[0];
  const aliases = await client.query<{
    alias_text: string;
    normalized_text: string;
    alias_kind: string;
    language: string;
  }>(
    `SELECT alias_text, normalized_text, alias_kind, language
     FROM web.semantic_aliases WHERE source_version_id = $1 ORDER BY alias_kind, alias_text`,
    [latest.version_id],
  );
  const outbound = await client.query<{
    relation_id: string;
    relation_role: string;
    target_asset_id: string;
    target_kind: SemanticAssetKind;
    target_code: string;
    target_name: string;
    rules: Record<string, unknown>;
  }>(
    `SELECT DISTINCT ON (r.relation_id)
       r.relation_id, r.relation_role, r.target_asset_id,
       ta.kind AS target_kind, ta.code AS target_code, tv.name AS target_name, r.rules
     FROM web.semantic_relations r
     JOIN web.semantic_assets ta ON ta.asset_id = r.target_asset_id
     JOIN web.semantic_scopes tos ON tos.scope_id = ta.owner_scope_id
     JOIN web.semantic_versions tv ON tv.asset_id = ta.asset_id AND tv.status = 'published'
     JOIN web.semantic_scopes tus ON tus.scope_id = tv.usage_scope_id
     WHERE r.source_version_id = $1
       AND ta.lifecycle = 'active'
       AND (tos.tenant_id IS NULL OR tos.tenant_id = $2)
       AND (tus.kind <> 'personal' OR tus.owner_user_id = $3)
     ORDER BY r.relation_id, tv.version_no DESC`,
    [latest.version_id, actor.tenantId, actor.userId],
  );
  const inbound = await client.query<{
    relation_id: string;
    relation_role: string;
    source_asset_id: string;
    source_kind: SemanticAssetKind;
    source_code: string;
    source_name: string;
  }>(
    `SELECT DISTINCT ON (sa.asset_id, r.relation_role)
       r.relation_id, r.relation_role, sa.asset_id AS source_asset_id,
       sa.kind AS source_kind, sa.code AS source_code, sv.name AS source_name
     FROM web.semantic_relations r
     JOIN web.semantic_versions sv ON sv.version_id = r.source_version_id AND sv.status = 'published'
     JOIN web.semantic_scopes sus ON sus.scope_id = sv.usage_scope_id
     JOIN web.semantic_assets sa ON sa.asset_id = sv.asset_id
     JOIN web.semantic_scopes sos ON sos.scope_id = sa.owner_scope_id
     WHERE r.target_asset_id = $1
       AND sa.lifecycle = 'active'
       AND (sos.tenant_id IS NULL OR sos.tenant_id = $2)
       AND (sus.kind <> 'personal' OR sus.owner_user_id = $3)
     ORDER BY sa.asset_id, r.relation_role, sv.version_no DESC`,
    [assetId, actor.tenantId, actor.userId],
  );
  const bindings = await client.query<{
    binding_id: string;
    version_id: string;
    mode: string;
    connection_id: string | null;
    source_locator: string;
    target_hash: string;
    status: string;
    trial_receipt: Record<string, unknown> | null;
    access_requirements: Record<string, unknown>;
    updated_at: string;
  }>(
    `SELECT binding_id, version_id, mode, connection_id, source_locator, target_hash,
            status, trial_receipt, access_requirements, updated_at
     FROM web.execution_bindings
     WHERE workspace_id = $1 AND version_id = $2
     ORDER BY created_at DESC`,
    [actor.workspaceId, latest.version_id],
  );

  return {
    assetId: asset.asset_id,
    kind: asset.kind,
    code: asset.code,
    domain: asset.domain,
    lifecycle: asset.lifecycle,
    openDraftId: asset.open_draft_id,
    createdBy: asset.created_by,
    createdAt: asset.created_at,
    updatedAt: asset.updated_at,
    ownerScopeId: asset.owner_scope_id,
    ownerScopeKind: asset.owner_scope_kind,
    ownerScopeName: asset.owner_scope_name,
    canMaintain: maintain,
    currentVersion: {
      versionId: latest.version_id,
      versionNo: latest.version_no,
      name: latest.name,
      summary: latest.summary,
      unit: latest.unit,
      responsibleRef: latest.responsible_ref,
      usageScopeId: latest.usage_scope_id,
      usageScopeKind: latest.usage_scope_kind,
      usageScopeName: latest.usage_scope_name,
      sourceId: latest.source_id,
      sourceLocation: latest.source_location,
      definition: latest.definition,
      contentHash: latest.content_hash,
      validationSummary: latest.validation_summary,
      status: latest.status,
      editedBy: latest.edited_by,
      createdAt: latest.created_at,
    },
    aliases: aliases.rows.map((a) => ({
      text: a.alias_text,
      normalized: a.normalized_text,
      kind: a.alias_kind,
      language: a.language,
    })),
    relations: {
      outbound: outbound.rows.map((r) => ({
        relationId: r.relation_id,
        role: r.relation_role,
        assetId: r.target_asset_id,
        kind: r.target_kind,
        code: r.target_code,
        name: r.target_name,
        rules: r.rules,
      })),
      inbound: inbound.rows.map((r) => ({
        relationId: r.relation_id,
        role: r.relation_role,
        assetId: r.source_asset_id,
        kind: r.source_kind,
        code: r.source_code,
        name: r.source_name,
      })),
    },
    bindings: bindings.rows.map((b) => ({
      bindingId: b.binding_id,
      versionId: b.version_id,
      mode: b.mode,
      connectionId: b.connection_id,
      sourceLocator: b.source_locator,
      targetHash: b.target_hash,
      status: b.status,
      trialReceipt: b.trial_receipt,
      accessRequirements: b.access_requirements,
      updatedAt: b.updated_at,
    })),
    versions: visibleVersions.map((v) => ({
      versionId: v.version_id,
      versionNo: v.version_no,
      name: v.name,
      status: v.status,
      contentHash: v.content_hash,
      editedBy: v.edited_by,
      createdAt: v.created_at,
    })),
  };
}

/**
 * 管理台「新建或修改资产并立即生效」（PRD 顶部修订 & TECH_DESIGN §3.2）：
 * 在同一幂等事务内检查权限、结构与依赖，追加不可变版本，关闭开放草稿，更新稳定（及已有灰度）分区清单。
 * 注意：新版定义不自动附带未核准的执行绑定，正式取数绑定仍须单独核准发布。
 */
export async function saveAndPublishAsset(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    requestKey: string;
    assetId?: string;
    expectedContentHash?: string;
    kind: SemanticAssetKind;
    code: string;
    domain: string;
    ownerScopeId?: string;
    usageScopeId?: string;
    sourceId?: string | null;
    sourceLocation?: string;
    name: string;
    summary: string;
    unit?: string;
    responsibleRef?: string;
    definition: Record<string, unknown>;
    aliases?: readonly { text: string; kind?: string }[];
    relations?: readonly { targetAssetId: string; role: string; rules?: Record<string, unknown> }[];
    note?: string;
  },
) {
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    input.assetId ? "asset.update_publish" : "asset.create_publish",
    input,
    async () => {
      // 确定维护归属与默认使用范围（个人维护的新术语默认发布至当前工作区；个人指标默认仅本人使用）
      let ownerScopeId = input.ownerScopeId;
      let existingAsset: {
        asset_id: string;
        owner_scope_id: string;
        kind: SemanticAssetKind;
        code: string;
        lifecycle: string;
      } | null = null;

      if (input.assetId) {
        const res = await client.query<{
          asset_id: string;
          owner_scope_id: string;
          kind: SemanticAssetKind;
          code: string;
          lifecycle: string;
        }>("SELECT asset_id, owner_scope_id, kind, code, lifecycle FROM web.semantic_assets WHERE asset_id = $1 FOR UPDATE", [
          input.assetId,
        ]);
        existingAsset = res.rows[0] || null;
        if (!existingAsset) throw new ApplicationError("not_found", "要修改的语义资产不存在。");
        ownerScopeId = existingAsset.owner_scope_id;
      } else if (!ownerScopeId) {
        ownerScopeId = await ensureScope(client, {
          kind: "personal",
          tenantId: actor.tenantId,
          ownerUserId: actor.userId,
          displayName: "个人维护",
        });
      }

      const ownerScopeRow = await client.query<ScopeRecord>(
        "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
        [ownerScopeId],
      );
      const ownerScope = ownerScopeRow.rows[0];
      if (!ownerScope) throw new ApplicationError("validation_failed", "维护归属作用域不存在。");
      if (!canMaintainScope(actor, ownerScope)) {
        throw new ApplicationError("forbidden", "当前身份无权维护所选归属范围的资产。");
      }
      if (
        ownerScope.kind === "personal" &&
        input.kind === "metric" &&
        !actor.permissions.has("semantics.draft") &&
        !actor.permissions.has("semantics.manage")
      ) {
        throw new ApplicationError("forbidden", "当前身份缺少个人指标草稿或维护权限。");
      }

      let usageScopeId = input.usageScopeId;
      if (!usageScopeId) {
        // 个人范围创建的术语默认保持个人私有，拥有分享权限者才可显式选择发布至工作区/组织
        usageScopeId = ownerScope.scope_id;
      }
      const usageScopeRow = await client.query<ScopeRecord>(
        "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
        [usageScopeId],
      );
      const usageScope = usageScopeRow.rows[0];
      if (!usageScope) throw new ApplicationError("validation_failed", "使用范围作用域不存在。");
      if (!canShareToScope(actor, ownerScope, usageScope)) {
        throw new ApplicationError("forbidden", "当前身份无权将该资产发布至目标使用范围。");
      }

      const findings = await validateDefinitionStructure(client, {
        assetId: input.assetId,
        kind: existingAsset?.kind ?? input.kind,
        code: existingAsset?.code ?? input.code,
        name: input.name,
        domain: input.domain,
        unit: input.unit,
        definition: input.definition,
        relations: input.relations,
      });
      const blocking = findings.filter((f) => f.severity === "error");
      if (blocking.length > 0) {
        throw new ApplicationError("validation_failed", blocking[0].message);
      }

      const assetId = existingAsset?.asset_id ?? randomUUID();
      let nextVersionNo = 1;
      let parentVersionId: string | null = null;
      if (existingAsset) {
        const latest = await client.query<{ version_id: string; version_no: number; content_hash: string }>(
          "SELECT version_id, version_no, content_hash FROM web.semantic_versions WHERE asset_id = $1 ORDER BY version_no DESC LIMIT 1",
          [existingAsset.asset_id],
        );
        if (latest.rows[0]) {
          if (
            input.expectedContentHash &&
            latest.rows[0].content_hash !== input.expectedContentHash
          ) {
            throw new ApplicationError("conflict", "资产定义已被他人更新，请刷新核对后再保存。");
          }
          nextVersionNo = latest.rows[0].version_no + 1;
          parentVersionId = latest.rows[0].version_id;
        }
      } else {
        // 核对同维护范围下 (owner_scope_id, kind, code) 唯一性
        const dup = await client.query<{ asset_id: string }>(
          "SELECT asset_id FROM web.semantic_assets WHERE owner_scope_id = $1 AND kind = $2 AND code = $3",
          [ownerScope.scope_id, input.kind, input.code],
        );
        if (dup.rows[0]) {
          throw new ApplicationError("conflict", `该维护范围内已存在同业务键资产：${input.code}`);
        }
        await client.query(
          `INSERT INTO web.semantic_assets
            (asset_id, owner_scope_id, kind, code, domain, lifecycle, open_draft_id, created_by)
           VALUES ($1,$2,$3,$4,$5,'active',NULL,$6)`,
          [assetId, ownerScope.scope_id, input.kind, input.code, input.domain, actor.userId],
        );
      }

      const contentHash = canonicalHash({
        kind: existingAsset?.kind ?? input.kind,
        code: existingAsset?.code ?? input.code,
        name: input.name.trim(),
        summary: input.summary.trim(),
        unit: (input.unit || "").trim(),
        usageScopeId: usageScope.scope_id,
        definition: input.definition,
      });
      const versionId = randomUUID();
      await client.query(
        `INSERT INTO web.semantic_versions
          (version_id, asset_id, version_no, parent_version_id, draft_id, usage_scope_id, source_id,
           source_location, name, summary, unit, responsible_ref, definition, content_hash, validation_summary, status, edited_by)
         VALUES ($1,$2,$3,$4,NULL,$5,$6,$7,$8,$9,$10,$11,$12::jsonb,$13,$14::jsonb,'published',$15)`,
        [
          versionId,
          assetId,
          nextVersionNo,
          parentVersionId,
          usageScope.scope_id,
          input.sourceId ?? null,
          input.sourceLocation ?? "",
          input.name.trim(),
          input.summary.trim(),
          (input.unit || "").trim(),
          (input.responsibleRef || "").trim(),
          JSON.stringify(input.definition),
          contentHash,
          JSON.stringify({ findings }),
          actor.userId,
        ],
      );
      if (parentVersionId) {
        await client.query(
          "UPDATE web.semantic_versions SET status = 'superseded' WHERE asset_id = $1 AND version_id <> $2 AND status = 'published'",
          [assetId, versionId],
        );
        await client.query(
          "UPDATE web.semantic_assets SET domain = $2, lifecycle = 'active', open_draft_id = NULL, updated_at = now() WHERE asset_id = $1",
          [assetId, input.domain],
        );
      }

      // 写入别名索引（默认自动包含规范显示名称）
      const aliasList = [{ text: input.name.trim(), kind: "preferred" }, ...(input.aliases || [])];
      const seenNorm = new Set<string>();
      for (const al of aliasList) {
        const norm = normalizeAlias(al.text);
        if (!norm || seenNorm.has(norm)) continue;
        seenNorm.add(norm);
        await client.query(
          `INSERT INTO web.semantic_aliases
            (alias_id, source_version_id, target_asset_id, scope_id, language, alias_text, normalized_text, alias_kind)
           VALUES ($1,$2,$3,$4,'zh-CN',$5,$6,$7) ON CONFLICT DO NOTHING`,
          [randomUUID(), versionId, assetId, usageScope.scope_id, al.text.trim(), norm, al.kind || "synonym"],
        );
      }

      // 写入出向关系边
      for (const rel of input.relations || []) {
        await client.query(
          `INSERT INTO web.semantic_relations
            (relation_id, source_version_id, target_asset_id, scope_id, relation_role, rules)
           VALUES ($1,$2,$3,$4,$5,$6::jsonb)`,
          [
            randomUUID(),
            versionId,
            rel.targetAssetId,
            usageScope.scope_id,
            rel.role,
            JSON.stringify(rel.rules || {}),
          ],
        );
      }

      // 原子更新对应分区的稳定清单（并同步灰度通道其他条目不变）
      const partitionScopeId = await resolvePartitionForScope(client, actor, ownerScope);
      const release = await updatePartitionDefinition(
        client,
        partitionScopeId,
        actor.userId,
        (assets) => {
          assets[assetId] = {
            assetId,
            versionId,
            versionNo: nextVersionNo,
            kind: existingAsset?.kind ?? input.kind,
            code: existingAsset?.code ?? input.code,
            domain: input.domain,
            contentHash,
            // 定义升级不沿用旧版本的绑定，须对新版单独核准执行绑定
            bindings: {},
          };
        },
        input.note || `保存并发布 ${input.name.trim()} v${nextVersionNo}`,
      );

      return {
        assetId,
        versionId,
        versionNo: nextVersionNo,
        contentHash,
        releaseId: release.releaseId,
        generation: release.generation,
        findings,
      };
    },
  );
}

/** 归档语义资产：校验预期摘要、检查活动引用阻断，从当前发布清单移除并保留全部历史版本。 */
export async function archiveAsset(
  client: SqlClient,
  actor: SemanticActorContext,
  assetId: string,
  input: { requestKey: string; expectedContentHash: string; reason?: string },
) {
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "asset.archive",
    { assetId, ...input },
    async () => {
      const assetRes = await client.query<{
        asset_id: string;
        owner_scope_id: string;
        lifecycle: string;
      }>("SELECT asset_id, owner_scope_id, lifecycle FROM web.semantic_assets WHERE asset_id = $1 FOR UPDATE", [
        assetId,
      ]);
      const asset = assetRes.rows[0];
      if (!asset) throw new ApplicationError("not_found", "语义资产不存在。");

      const ownerScope = (
        await client.query<ScopeRecord>(
          "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
          [asset.owner_scope_id],
        )
      ).rows[0];
      if (!ownerScope || !canMaintainScope(actor, ownerScope)) {
        throw new ApplicationError("forbidden", "当前身份无权归档该语义资产。");
      }

      const latest = await client.query<{ version_id: string; content_hash: string }>(
        "SELECT version_id, content_hash FROM web.semantic_versions WHERE asset_id = $1 ORDER BY version_no DESC LIMIT 1",
        [assetId],
      );
      if (latest.rows[0] && latest.rows[0].content_hash !== input.expectedContentHash) {
        throw new ApplicationError("conflict", "资产版本已更新，请刷新核对后再删除归档。");
      }

      // 检查是否仍被其他有效已发布定义引用
      const refs = await client.query<{ code: string; name: string; relation_role: string }>(
        `SELECT DISTINCT sa.code, sv.name, r.relation_role
         FROM web.semantic_relations r
         JOIN web.semantic_versions sv ON sv.version_id = r.source_version_id
         JOIN web.semantic_assets sa ON sa.asset_id = sv.asset_id
         WHERE r.target_asset_id = $1 AND sv.status = 'published' AND sa.lifecycle = 'active' AND sa.asset_id <> $1`,
        [assetId],
      );
      if (refs.rows.length > 0) {
        throw new ApplicationError(
          "conflict",
          `该资产仍被 ${refs.rows.map((r) => r.name).join("、")} 引用，请先调整相关定义后再删除。`,
        );
      }

      await client.query(
        "UPDATE web.semantic_assets SET lifecycle = 'archived', open_draft_id = NULL, updated_at = now() WHERE asset_id = $1",
        [assetId],
      );
      const partitionScopeId = await resolvePartitionForScope(client, actor, ownerScope);
      const release = await updatePartitionDefinition(
        client,
        partitionScopeId,
        actor.userId,
        (assets) => {
          delete assets[assetId];
        },
        input.reason || `归档语义资产 ${assetId}`,
      );
      return { assetId, lifecycle: "archived", releaseId: release.releaseId, generation: release.generation };
    },
  );
}

/** 列出当前租户/工作区可见来源及登记新来源（Schema / SQL / BI / 报表 / 文档）。 */
export async function listSources(client: SqlClient, actor: SemanticActorContext) {
  const rows = await client.query<{
    source_id: string;
    owner_scope_id: string;
    source_kind: string;
    locator: string;
    source_version: string;
    content_hash: string;
    connection_id: string | null;
    title: string;
    excerpt: Record<string, unknown>;
    responsible_ref: string;
    status: string;
    created_by: string;
    created_at: string;
  }>(
    `SELECT s.* FROM web.semantic_source s
     JOIN web.semantic_scopes sc ON sc.scope_id = s.owner_scope_id
     WHERE (sc.tenant_id IS NULL OR sc.tenant_id = $1)
       AND (sc.workspace_id IS NULL OR sc.workspace_id = $2)
     ORDER BY s.created_at DESC`,
    [actor.tenantId, actor.workspaceId],
  );
  return {
    items: rows.rows.map((r) => ({
      sourceId: r.source_id,
      ownerScopeId: r.owner_scope_id,
      sourceKind: r.source_kind,
      locator: r.locator,
      sourceVersion: r.source_version,
      contentHash: r.content_hash,
      connectionId: r.connection_id,
      title: r.title,
      excerpt: r.excerpt,
      responsibleRef: r.responsible_ref,
      status: r.status,
      createdBy: r.created_by,
      createdAt: r.created_at,
    })),
  };
}

export async function registerSource(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    requestKey: string;
    ownerScopeId?: string;
    sourceKind: "schema" | "sql" | "bi" | "report" | "document" | "seed_package" | "connection";
    locator: string;
    sourceVersion: string;
    connectionId?: string | null;
    title: string;
    excerpt: Record<string, unknown>;
    responsibleRef?: string;
  },
) {
  return checkOrStoreIdempotentEvent(client, actor, input.requestKey, "source.register", input, async () => {
    const ownerScopeId =
      input.ownerScopeId ||
      (await ensureScope(client, {
        kind: "workspace",
        tenantId: actor.tenantId,
        workspaceId: actor.workspaceId,
        displayName: `${actor.tenantName} / ${actor.workspaceName}`,
      }));
    const scope = (
      await client.query<ScopeRecord>(
        "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
        [ownerScopeId],
      )
    ).rows[0];
    if (!scope || !canMaintainScope(actor, scope)) {
      throw new ApplicationError("forbidden", "当前身份无权在该范围登记语义来源。");
    }
    const contentHash = sha256Hex(
      `${input.sourceKind}:${input.locator}:${input.sourceVersion}:${canonicalHash(input.excerpt)}`,
    );
    const sourceId = randomUUID();
    await client.query(
      `INSERT INTO web.semantic_source
        (source_id, owner_scope_id, tenant_id, workspace_id, source_kind, locator, source_version,
         content_hash, connection_id, title, excerpt, responsible_ref, status, created_by)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11::jsonb,$12,'active',$13)
       ON CONFLICT (owner_scope_id, locator, source_version) DO UPDATE
       SET title = EXCLUDED.title, excerpt = EXCLUDED.excerpt, content_hash = EXCLUDED.content_hash,
           responsible_ref = EXCLUDED.responsible_ref, updated_at = now()
       RETURNING source_id`,
      [
        sourceId,
        scope.scope_id,
        scope.tenant_id,
        scope.workspace_id,
        input.sourceKind,
        input.locator.trim(),
        input.sourceVersion.trim(),
        contentHash,
        input.connectionId ?? null,
        input.title.trim(),
        JSON.stringify(input.excerpt),
        (input.responsibleRef || "").trim(),
        actor.userId,
      ],
    );
    const saved = await client.query<{ source_id: string }>(
      "SELECT source_id FROM web.semantic_source WHERE owner_scope_id = $1 AND locator = $2 AND source_version = $3",
      [scope.scope_id, input.locator.trim(), input.sourceVersion.trim()],
    );
    return { sourceId: saved.rows[0].source_id, contentHash };
  });
}

/** 列出当前租户可用的作用域、成员与治理职责，并支持管理员配置部门/职责/成员关系。 */
export async function listScopesAndGrants(client: SqlClient, actor: SemanticActorContext) {
  const scopes = await client.query<ScopeRecord>(
    `SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name
     FROM web.semantic_scopes
     WHERE status = 'active' AND (tenant_id IS NULL OR tenant_id = $1)
       AND (workspace_id IS NULL OR workspace_id = $2)
     ORDER BY CASE kind WHEN 'platform' THEN 1 WHEN 'tenant' THEN 2 WHEN 'workspace' THEN 3 WHEN 'department' THEN 4 WHEN 'role' THEN 5 ELSE 6 END, display_name`,
    [actor.tenantId, actor.workspaceId],
  );
  const memberships = await client.query<{
    scope_id: string;
    user_id: string;
    display_name: string;
    login_name: string;
    status: string;
  }>(
    `SELECT m.scope_id, m.user_id, u.display_name, u.login_name, m.status
     FROM web.semantic_scope_memberships m
     JOIN web.semantic_scopes s ON s.scope_id = m.scope_id
     JOIN web.app_user u ON u.id = m.user_id
     WHERE s.tenant_id = $1 AND m.status = 'active'`,
    [actor.tenantId],
  );
  const grants = await client.query<{
    grant_id: string;
    scope_id: string;
    user_id: string;
    duty: SemanticDuty;
    active: boolean;
  }>(
    `SELECT g.grant_id, g.scope_id, g.user_id, g.duty, g.active
     FROM web.semantic_scope_grants g
     JOIN web.semantic_scopes s ON s.scope_id = g.scope_id
     WHERE (s.tenant_id IS NULL OR s.tenant_id = $1) AND g.active = true`,
    [actor.tenantId],
  );

  return {
    scopes: scopes.rows
      .filter((s) => s.kind !== "personal" || s.owner_user_id === actor.userId)
      .map((s) => ({
        scopeId: s.scope_id,
        kind: s.kind,
        departmentKey: s.department_key,
        displayName: s.display_name,
        canMaintain: canMaintainScope(actor, s),
      })),
    memberships: memberships.rows.map((m) => ({
      scopeId: m.scope_id,
      userId: m.user_id,
      displayName: m.display_name,
      loginName: m.login_name,
    })),
    grants: grants.rows.map((g) => ({
      grantId: g.grant_id,
      scopeId: g.scope_id,
      userId: g.user_id,
      duty: g.duty,
    })),
  };
}

export async function upsertDepartmentScope(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { kind: "department" | "role"; departmentKey: string; displayName: string },
) {
  if (actor.tenantRole !== "admin" && !actor.permissions.has("semantics.manage")) {
    throw new ApplicationError("forbidden", "需要语义管理权限方可创建部门或岗位范围。");
  }
  const existing = await client.query<{ scope_id: string }>(
    `SELECT scope_id FROM web.semantic_scopes
     WHERE tenant_id = $1 AND workspace_id IS NULL AND kind = $2 AND department_key = $3`,
    [actor.tenantId, input.kind, input.departmentKey],
  );
  if (existing.rows[0]) {
    await client.query(
      "UPDATE web.semantic_scopes SET display_name = $2, status = 'active', updated_at = now() WHERE scope_id = $1",
      [existing.rows[0].scope_id, input.displayName.trim()],
    );
    return { scopeId: existing.rows[0].scope_id };
  }
  const scopeId = randomUUID();
  await client.query(
    `INSERT INTO web.semantic_scopes (scope_id, kind, tenant_id, department_key, display_name)
     VALUES ($1,$2,$3,$4,$5)`,
    [scopeId, input.kind, actor.tenantId, input.departmentKey, input.displayName.trim()],
  );
  return { scopeId };
}

export async function setScopeMembership(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { scopeId: string; userId: string; active: boolean },
) {
  if (actor.tenantRole !== "admin" && !actor.permissions.has("semantics.manage")) {
    throw new ApplicationError("forbidden", "需要语义管理权限方可调整组织成员归属。");
  }
  const scope = (
    await client.query<{ tenant_id: string | null }>(
      "SELECT tenant_id FROM web.semantic_scopes WHERE scope_id = $1",
      [input.scopeId],
    )
  ).rows[0];
  if (!scope || scope.tenant_id !== actor.tenantId) {
    throw new ApplicationError("not_found", "目标作用域不存在。");
  }
  // 校验目标成员属于当前租户且状态正常，防止将跨租户用户注入本租户部门
  const memberCheck = await client.query<{ user_id: string }>(
    "SELECT user_id FROM web.tenant_member WHERE tenant_id = $1 AND user_id = $2 AND status = 'active'",
    [actor.tenantId, input.userId],
  );
  if (memberCheck.rows.length === 0) {
    throw new ApplicationError("validation_failed", "目标用户不是当前租户的有效成员。");
  }
  await client.query(
    `INSERT INTO web.semantic_scope_memberships (scope_id, user_id, status, assigned_by)
     VALUES ($1,$2,$3,$4)
     ON CONFLICT (scope_id, user_id) DO UPDATE
     SET status = EXCLUDED.status, assigned_by = EXCLUDED.assigned_by, updated_at = now()`,
    [input.scopeId, input.userId, input.active ? "active" : "revoked", actor.userId],
  );
  return { scopeId: input.scopeId, userId: input.userId, active: input.active };
}

export async function setScopeGrant(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { scopeId: string; userId: string; duty: SemanticDuty; active: boolean },
) {
  if (actor.tenantRole !== "admin" && !actor.permissions.has("semantics.manage") && !actor.isPlatformAdmin) {
    throw new ApplicationError("forbidden", "需要管理员或语义管理权限方可配置治理职责。");
  }
  const scope = (
    await client.query<{ kind: SemanticScopeKind; tenant_id: string | null }>(
      "SELECT kind, tenant_id FROM web.semantic_scopes WHERE scope_id = $1",
      [input.scopeId],
    )
  ).rows[0];
  if (!scope) throw new ApplicationError("not_found", "目标作用域不存在。");
  if (scope.kind === "platform" && !actor.isPlatformAdmin) {
    throw new ApplicationError("forbidden", "只有平台管理员可授予平台级语义职责。");
  }
  if (scope.tenant_id && scope.tenant_id !== actor.tenantId) {
    throw new ApplicationError("not_found", "目标作用域不存在。");
  }
  if (scope.kind !== "platform") {
    const memberCheck = await client.query<{ user_id: string }>(
      "SELECT user_id FROM web.tenant_member WHERE tenant_id = $1 AND user_id = $2 AND status = 'active'",
      [actor.tenantId, input.userId],
    );
    if (memberCheck.rows.length === 0) {
      throw new ApplicationError("validation_failed", "目标用户不是当前租户的有效成员。");
    }
  }
  await client.query(
    `INSERT INTO web.semantic_scope_grants (grant_id, scope_id, user_id, duty, active, granted_by)
     VALUES ($1,$2,$3,$4,$5,$6)
     ON CONFLICT (scope_id, user_id, duty) DO UPDATE
     SET active = EXCLUDED.active, granted_by = EXCLUDED.granted_by, updated_at = now()`,
    [randomUUID(), input.scopeId, input.userId, input.duty, input.active, actor.userId],
  );
  return { scopeId: input.scopeId, userId: input.userId, duty: input.duty, active: input.active };
}
