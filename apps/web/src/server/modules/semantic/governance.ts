import "server-only";
import { randomUUID } from "node:crypto";
import type { SqlClient } from "../../platform/db";
import { ApplicationError } from "../../platform/errors";
import type {
  PartitionManifest,
  ReviewFinding,
  SemanticActorContext,
  SemanticAssetKind,
  SemanticScopeKind,
} from "./types";
import { canonicalHash, normalizeAlias } from "./types";
import {
  checkOrStoreIdempotentEvent,
  resolvePartitionForScope,
  validateDefinitionStructure,
} from "./catalog";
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

/** 计算两级审批与发布绑定的不可变摘要（任一字段变更都将令旧审批自动失效）。 */
export function computeApprovalDigest(parts: {
  versionId: string;
  contentHash: string;
  partitionScopeId: string;
  bindingId: string | null;
  bindingHash: string | null;
}): string {
  return canonicalHash(parts);
}

/** 校验治理操作目标作用域的租户/工作区/平台归属边界（跨租户统一返回 404 防探测）。 */
function assertGovernanceScopeAccess(
  actor: SemanticActorContext,
  scope: ScopeRecord | undefined,
  actionLabel: string,
): asserts scope is ScopeRecord {
  if (!scope) {
    throw new ApplicationError("not_found", `待${actionLabel}的目标作用域不存在。`);
  }
  if (scope.kind === "platform") {
    if (!actor.isPlatformAdmin) {
      throw new ApplicationError("forbidden", `仅平台管理员可对平台级语义分区执行${actionLabel}。`);
    }
    return;
  }
  if (scope.tenant_id !== actor.tenantId) {
    throw new ApplicationError("not_found", `待${actionLabel}的语义目标不存在。`);
  }
  if (scope.kind === "workspace" && scope.workspace_id && scope.workspace_id !== actor.workspaceId) {
    throw new ApplicationError("not_found", `待${actionLabel}的语义目标不存在。`);
  }
}

/**
 * 创建或续编资产草稿修订版本（支持管理台审稿流与 Chat 建草稿/修订入口）：
 * 校验维护权、分享权与 expectedContentHash（防并发覆写返回 409），已送审草稿须退回后方可续编。
 */
export async function createOrUpdateDraft(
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
  },
) {
  if (!actor.permissions.has("semantics.draft") && !actor.permissions.has("semantics.manage") && actor.tenantRole !== "admin") {
    throw new ApplicationError("forbidden", "当前身份缺少创建语义草稿权限（semantics.draft）。");
  }
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    input.assetId ? "revision.update_draft" : "revision.create_draft",
    input,
    async () => {
      let existingAsset: {
        asset_id: string;
        owner_scope_id: string;
        kind: SemanticAssetKind;
        code: string;
        open_draft_id: string | null;
      } | null = null;
      let ownerScopeId = input.ownerScopeId;

      if (input.assetId) {
        const res = await client.query<{
          asset_id: string;
          owner_scope_id: string;
          kind: SemanticAssetKind;
          code: string;
          open_draft_id: string | null;
        }>(
          "SELECT asset_id, owner_scope_id, kind, code, open_draft_id FROM web.semantic_assets WHERE asset_id = $1 FOR UPDATE",
          [input.assetId],
        );
        existingAsset = res.rows[0] || null;
        if (!existingAsset) throw new ApplicationError("not_found", "要修订的语义资产不存在。");
        ownerScopeId = existingAsset.owner_scope_id;
      } else if (!ownerScopeId) {
        ownerScopeId = await ensureScope(client, {
          kind: "personal",
          tenantId: actor.tenantId,
          ownerUserId: actor.userId,
          displayName: "个人维护",
        });
      }

      const ownerScope = (
        await client.query<ScopeRecord>(
          "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
          [ownerScopeId],
        )
      ).rows[0];
      if (!ownerScope || !canMaintainScope(actor, ownerScope)) {
        throw new ApplicationError("forbidden", "当前身份无权维护该归属范围的资产。");
      }

      const usageScopeId = input.usageScopeId || ownerScope.scope_id;
      const usageScope = (
        await client.query<ScopeRecord>(
          "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
          [usageScopeId],
        )
      ).rows[0];
      if (!usageScope || !canShareToScope(actor, ownerScope, usageScope)) {
        throw new ApplicationError("forbidden", "当前身份无权选择该发布使用范围。");
      }

      const assetId = existingAsset?.asset_id ?? randomUUID();
      let nextVersionNo = 1;
      let parentVersionId: string | null = null;
      let draftId = existingAsset?.open_draft_id ?? randomUUID();

      if (existingAsset) {
        const latest = await client.query<{
          version_id: string;
          version_no: number;
          status: string;
          content_hash: string;
          draft_id: string | null;
        }>(
          "SELECT version_id, version_no, status, content_hash, draft_id FROM web.semantic_versions WHERE asset_id = $1 ORDER BY version_no DESC LIMIT 1",
          [existingAsset.asset_id],
        );
        if (latest.rows[0]) {
          if (["pending_business", "pending_data", "approved"].includes(latest.rows[0].status)) {
            throw new ApplicationError(
              "conflict",
              "当前修订已进入审批或已批准状态，须先退回后方可继续编辑。",
            );
          }
          if (
            input.expectedContentHash &&
            latest.rows[0].content_hash !== input.expectedContentHash
          ) {
            throw new ApplicationError("conflict", "资产草稿已被其他入口更新，请刷新核对后再保存。");
          }
          nextVersionNo = latest.rows[0].version_no + 1;
          parentVersionId = latest.rows[0].version_id;
          draftId = latest.rows[0].draft_id || existingAsset.open_draft_id || randomUUID();
        }
      } else {
        const dup = await client.query<{ asset_id: string }>(
          "SELECT asset_id FROM web.semantic_assets WHERE owner_scope_id = $1 AND kind = $2 AND code = $3",
          [ownerScope.scope_id, input.kind, input.code],
        );
        if (dup.rows[0]) {
          throw new ApplicationError("conflict", `同维护范围内已存在业务键 ${input.code}。`);
        }
        await client.query(
          `INSERT INTO web.semantic_assets
            (asset_id, owner_scope_id, kind, code, domain, lifecycle, open_draft_id, created_by)
           VALUES ($1,$2,$3,$4,$5,'draft',$6,$7)`,
          [assetId, ownerScope.scope_id, input.kind, input.code, input.domain, draftId, actor.userId],
        );
      }

      const findings = await validateDefinitionStructure(client, {
        assetId,
        kind: existingAsset?.kind ?? input.kind,
        code: existingAsset?.code ?? input.code,
        name: input.name,
        domain: input.domain,
        unit: input.unit,
        definition: input.definition,
        relations: input.relations,
      });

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
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13::jsonb,$14,$15::jsonb,'draft',$16)`,
        [
          versionId,
          assetId,
          nextVersionNo,
          parentVersionId,
          draftId,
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
      await client.query(
        "UPDATE web.semantic_assets SET open_draft_id = $2, updated_at = now() WHERE asset_id = $1",
        [assetId, draftId],
      );

      // 写入别名与关系边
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

      return {
        assetId,
        versionId,
        versionNo: nextVersionNo,
        draftId,
        contentHash,
        status: "draft",
        findings,
      };
    },
  );
}

/** 审查修订版本：输出结构校验错误、同名/别名冲突告警及反向依赖影响面预览。 */
export async function reviewRevision(
  client: SqlClient,
  actor: SemanticActorContext,
  versionId: string,
) {
  const row = (
    await client.query<{
      version_id: string;
      asset_id: string;
      version_no: number;
      kind: SemanticAssetKind;
      code: string;
      domain: string;
      name: string;
      summary: string;
      unit: string;
      definition: Record<string, unknown>;
      content_hash: string;
      status: string;
      owner_scope_id: string;
      owner_kind: SemanticScopeKind;
      owner_tenant_id: string | null;
      owner_workspace_id: string | null;
      owner_department_key: string | null;
      owner_user_id: string | null;
      owner_display_name: string;
    }>(
      `SELECT v.version_id, v.asset_id, v.version_no, a.kind, a.code, a.domain,
              v.name, v.summary, v.unit, v.definition, v.content_hash, v.status,
              a.owner_scope_id, os.kind AS owner_kind, os.tenant_id AS owner_tenant_id,
              os.workspace_id AS owner_workspace_id, os.department_key AS owner_department_key,
              os.owner_user_id AS owner_user_id, os.display_name AS owner_display_name
       FROM web.semantic_versions v
       JOIN web.semantic_assets a ON a.asset_id = v.asset_id
       JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
       WHERE v.version_id = $1`,
      [versionId],
    )
  ).rows[0];
  if (!row || (row.owner_tenant_id && row.owner_tenant_id !== actor.tenantId)) {
    throw new ApplicationError("not_found", "待审查的语义版本不存在。");
  }
  const ownerScope: ScopeRecord = {
    scope_id: row.owner_scope_id,
    kind: row.owner_kind,
    tenant_id: row.owner_tenant_id,
    workspace_id: row.owner_workspace_id,
    department_key: row.owner_department_key,
    owner_user_id: row.owner_user_id,
    display_name: row.owner_display_name,
  };
  const isMaintainer = canMaintainScope(actor, ownerScope);
  // 未送审草稿或已退回修订仅允许维护者本人查看，禁止其他成员窥探个人/部门草稿
  if ((row.status === "draft" || row.status === "returned") && !isMaintainer) {
    throw new ApplicationError("not_found", "待审查的语义版本不存在。");
  }
  if (["pending_business", "pending_data", "approved"].includes(row.status) && !isMaintainer) {
    const ownerDuties = actor.dutiesByScope.get(row.owner_scope_id);
    const canReview =
      actor.tenantRole === "admin" ||
      actor.permissions.has("semantics.approve") ||
      actor.permissions.has("semantics.publish") ||
      actor.permissions.has("semantics.manage") ||
      (ownerDuties?.has("approve_business") ?? false) ||
      (ownerDuties?.has("approve_data") ?? false) ||
      (ownerDuties?.has("publish") ?? false);
    if (!canReview) {
      throw new ApplicationError("not_found", "待审查的语义版本不存在。");
    }
  }

  const rels = await client.query<{ target_asset_id: string; relation_role: string }>(
    "SELECT target_asset_id, relation_role FROM web.semantic_relations WHERE source_version_id = $1",
    [versionId],
  );
  const findings: ReviewFinding[] = await validateDefinitionStructure(client, {
    assetId: row.asset_id,
    kind: row.kind,
    code: row.code,
    name: row.name,
    domain: row.domain,
    unit: row.unit,
    definition: row.definition,
    relations: rels.rows.map((r) => ({ targetAssetId: r.target_asset_id, role: r.relation_role })),
  });

  // 同名/别名冲突告警（供人工判断是否需拆词或澄清）
  const normName = normalizeAlias(row.name);
  const conflicts = await client.query<{ asset_id: string; code: string; name: string }>(
    `SELECT DISTINCT a.asset_id, a.code, v.name
     FROM web.semantic_aliases al
     JOIN web.semantic_assets a ON a.asset_id = al.target_asset_id
     JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
     JOIN web.semantic_versions v ON v.version_id = al.source_version_id AND v.status = 'published'
     WHERE al.normalized_text = $1
       AND a.asset_id <> $2
       AND a.lifecycle = 'active'
       AND (os.tenant_id IS NULL OR os.tenant_id = $3)`,
    [normName, row.asset_id, actor.tenantId],
  );
  for (const c of conflicts.rows) {
    findings.push({
      severity: "warning",
      code: "homonym_conflict",
      field: "name",
      message: `名称「${row.name}」与已发布资产「${c.name}（${c.code}）」存在同名/别名重叠。`,
      suggestion: "请确认适用部门或事件口径差异，必要时在术语词条中明确消歧说明。",
    });
  }

  // 反查受影响的依赖指标与已登记查询/报表引用（单一 pg.Client 顺序执行避免管线弃用告警）
  const dependentAssets = await client.query<{
    asset_id: string;
    code: string;
    name: string;
    relation_role: string;
  }>(
    `SELECT DISTINCT sa.asset_id, sa.code, sv.name, r.relation_role
     FROM web.semantic_relations r
     JOIN web.semantic_versions sv ON sv.version_id = r.source_version_id AND sv.status = 'published'
     JOIN web.semantic_assets sa ON sa.asset_id = sv.asset_id AND sa.lifecycle = 'active'
     WHERE r.target_asset_id = $1 AND sa.asset_id <> $1`,
    [row.asset_id],
  );
  const references = await client.query<{ ref_kind: string; ref_id: string; ref_title: string }>(
    `SELECT ref_kind, ref_id, ref_title FROM web.semantic_reference
     WHERE workspace_id = $1 AND $2::uuid = ANY(asset_ids)`,
    [actor.workspaceId, row.asset_id],
  );
  const reviews = await client.query<{
    step: string;
    decision: string;
    actor_user_id: string;
    comment: string;
    created_at: string;
    approval_digest: string;
  }>(
    `SELECT step, decision, actor_user_id, comment, created_at, approval_digest
     FROM web.semantic_reviews WHERE version_id = $1 ORDER BY created_at DESC`,
    [versionId],
  );

  return {
    versionId: row.version_id,
    assetId: row.asset_id,
    versionNo: row.version_no,
    code: row.code,
    name: row.name,
    status: row.status,
    contentHash: row.content_hash,
    canSubmit: findings.every((f) => f.severity !== "error"),
    findings,
    impact: {
      dependentAssets: dependentAssets.rows,
      registeredReferences: references.rows,
      coverageNotice: "已列出系统内登记的依赖。请补充核对外部报表与查询。",
    },
    reviews: reviews.rows,
  };
}

/** 提交修订草稿进入两级人工审批流（草稿/退回 -> 待业务评审）。 */
export async function submitRevision(
  client: SqlClient,
  actor: SemanticActorContext,
  versionId: string,
  input: {
    requestKey: string;
    expectedContentHash: string;
    bindingId?: string | null;
    note?: string;
  },
) {
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "revision.submit",
    { versionId, ...input },
    async () => {
      const row = (
        await client.query<{
          version_id: string;
          asset_id: string;
          status: string;
          content_hash: string;
          owner_scope_id: string;
        }>(
          `SELECT v.version_id, v.asset_id, v.status, v.content_hash, a.owner_scope_id
           FROM web.semantic_versions v
           JOIN web.semantic_assets a ON a.asset_id = v.asset_id
           WHERE v.version_id = $1 FOR UPDATE`,
          [versionId],
        )
      ).rows[0];
      if (!row) throw new ApplicationError("not_found", "待送审版本不存在。");
      if (!["draft", "returned"].includes(row.status)) {
        throw new ApplicationError("conflict", `当前版本状态为 ${row.status}，无法重复提交评审。`);
      }
      if (row.content_hash !== input.expectedContentHash) {
        throw new ApplicationError("conflict", "草稿内容已变化，请刷新后再送审。");
      }
      const ownerScope = (
        await client.query<ScopeRecord>(
          "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
          [row.owner_scope_id],
        )
      ).rows[0];
      if (!ownerScope || !canMaintainScope(actor, ownerScope)) {
        throw new ApplicationError("forbidden", "只有资产维护者可提交评审。");
      }

      const review = await reviewRevision(client, actor, versionId);
      if (!review.canSubmit) {
        throw new ApplicationError(
          "validation_failed",
          review.findings.find((f) => f.severity === "error")?.message || "存在阻断性校验错误，无法提交评审。",
        );
      }

      let bindingHash: string | null = null;
      if (input.bindingId) {
        const b = (
          await client.query<{ target_hash: string; workspace_id: string; version_id: string }>(
            "SELECT target_hash, workspace_id, version_id FROM web.execution_bindings WHERE binding_id = $1",
            [input.bindingId],
          )
        ).rows[0];
        if (!b || b.workspace_id !== actor.workspaceId || b.version_id !== versionId) {
          throw new ApplicationError("not_found", "关联的工作区执行绑定不存在。");
        }
        bindingHash = b.target_hash;
      }

      const partitionScopeId = await resolvePartitionForScope(client, actor, ownerScope);
      const approvalDigest = computeApprovalDigest({
        versionId,
        contentHash: row.content_hash,
        partitionScopeId,
        bindingId: input.bindingId ?? null,
        bindingHash,
      });

      await client.query(
        `INSERT INTO web.semantic_reviews
          (review_id, partition_scope_id, version_id, binding_id, approval_digest, step, decision, actor_user_id, comment, findings)
         VALUES ($1,$2,$3,$4,$5,'submit','submitted',$6,$7,$8::jsonb)`,
        [
          randomUUID(),
          partitionScopeId,
          versionId,
          input.bindingId ?? null,
          approvalDigest,
          actor.userId,
          input.note || "",
          JSON.stringify(review.findings),
        ],
      );
      await client.query(
        "UPDATE web.semantic_versions SET status = 'pending_business', validation_summary = $2::jsonb WHERE version_id = $1",
        [versionId, JSON.stringify({ findings: review.findings, approvalDigest, bindingId: input.bindingId ?? null })],
      );

      return { versionId, status: "pending_business", approvalDigest, partitionScopeId };
    },
  );
}

/** 业务专家审批（第一级审批：强制职责分离，禁止作者/编辑者/提交者/绑定作者自审）。 */
export async function approveBusinessRevision(
  client: SqlClient,
  actor: SemanticActorContext,
  versionId: string,
  input: { requestKey: string; comment?: string },
) {
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "revision.approve_business",
    { versionId, ...input },
    async () => {
      const row = (
        await client.query<{
          version_id: string;
          status: string;
          content_hash: string;
          edited_by: string;
          created_by: string;
          owner_scope_id: string;
          validation_summary: { approvalDigest?: string; bindingId?: string | null };
        }>(
          `SELECT v.version_id, v.status, v.content_hash, v.edited_by, a.created_by, a.owner_scope_id, v.validation_summary
           FROM web.semantic_versions v
           JOIN web.semantic_assets a ON a.asset_id = v.asset_id
           WHERE v.version_id = $1 FOR UPDATE`,
          [versionId],
        )
      ).rows[0];
      if (!row) throw new ApplicationError("not_found", "待业务评审版本不存在。");
      const ownerScope = (
        await client.query<ScopeRecord>(
          "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
          [row.owner_scope_id],
        )
      ).rows[0];
      assertGovernanceScopeAccess(actor, ownerScope, "业务评审");
      if (row.status !== "pending_business") {
        throw new ApplicationError("conflict", `当前状态为 ${row.status}，无法执行业务评审批准。`);
      }

      const partitionScopeId = await resolvePartitionForScope(client, actor, ownerScope);
      const hasDuty =
        (actor.dutiesByScope.get(row.owner_scope_id)?.has("approve_business") ?? false) ||
        (actor.dutiesByScope.get(partitionScopeId)?.has("approve_business") ?? false) ||
        actor.permissions.has("semantics.approve");
      if (!hasDuty) {
        throw new ApplicationError("forbidden", "当前身份缺少业务专家评审权限。");
      }

      // 职责分离校验：业务审批人不得为资产创建者、版本编辑者、提交者或绑定作者
      const submitRow = (
        await client.query<{ actor_user_id: string; binding_id: string | null; approval_digest: string }>(
          `SELECT actor_user_id, binding_id, approval_digest FROM web.semantic_reviews
           WHERE version_id = $1 AND step = 'submit' ORDER BY created_at DESC LIMIT 1`,
          [versionId],
        )
      ).rows[0];
      if (!submitRow) throw new ApplicationError("conflict", "缺少送审记录，无法审批。");
      const forbiddenActors = new Set([row.created_by, row.edited_by, submitRow.actor_user_id]);
      if (submitRow.binding_id) {
        const b = (
          await client.query<{ created_by: string; target_hash: string }>(
            "SELECT created_by, target_hash FROM web.execution_bindings WHERE binding_id = $1",
            [submitRow.binding_id],
          )
        ).rows[0];
        if (b) {
          forbiddenActors.add(b.created_by);
          const expectedDigest = computeApprovalDigest({
            versionId,
            contentHash: row.content_hash,
            partitionScopeId,
            bindingId: submitRow.binding_id,
            bindingHash: b.target_hash,
          });
          if (expectedDigest !== submitRow.approval_digest) {
            throw new ApplicationError("conflict", "绑定模板已在送审后被修改，旧送审摘要已失效，请重新送审。");
          }
        }
      }
      if (forbiddenActors.has(actor.userId)) {
        throw new ApplicationError("forbidden", "职责分离要求：作者、编辑者、提交者或绑定创建者不得参与业务自审。");
      }

      await client.query(
        `INSERT INTO web.semantic_reviews
          (review_id, partition_scope_id, version_id, binding_id, approval_digest, step, decision, actor_user_id, comment)
         VALUES ($1,$2,$3,$4,$5,'business','approved',$6,$7)`,
        [
          randomUUID(),
          partitionScopeId,
          versionId,
          submitRow.binding_id,
          submitRow.approval_digest,
          actor.userId,
          input.comment || "",
        ],
      );
      await client.query("UPDATE web.semantic_versions SET status = 'pending_data' WHERE version_id = $1", [
        versionId,
      ]);
      return { versionId, status: "pending_data", approvalDigest: submitRow.approval_digest };
    },
  );
}

/** 数据负责人审批（第二级审批：须先完成业务审批、与业务审批人不同，且若有绑定则须具备有效试算回执）。 */
export async function approveDataRevision(
  client: SqlClient,
  actor: SemanticActorContext,
  versionId: string,
  input: { requestKey: string; comment?: string },
) {
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "revision.approve_data",
    { versionId, ...input },
    async () => {
      const row = (
        await client.query<{
          version_id: string;
          status: string;
          content_hash: string;
          edited_by: string;
          created_by: string;
          owner_scope_id: string;
        }>(
          `SELECT v.version_id, v.status, v.content_hash, v.edited_by, a.created_by, a.owner_scope_id
           FROM web.semantic_versions v
           JOIN web.semantic_assets a ON a.asset_id = v.asset_id
           WHERE v.version_id = $1 FOR UPDATE`,
          [versionId],
        )
      ).rows[0];
      if (!row) throw new ApplicationError("not_found", "待数据审批版本不存在。");
      const ownerScope = (
        await client.query<ScopeRecord>(
          "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
          [row.owner_scope_id],
        )
      ).rows[0];
      assertGovernanceScopeAccess(actor, ownerScope, "数据审批");
      if (row.status !== "pending_data") {
        throw new ApplicationError("conflict", `必须先完成业务评审（当前状态：${row.status}），不可越级执行数据审批。`);
      }

      const partitionScopeId = await resolvePartitionForScope(client, actor, ownerScope);
      const hasDuty =
        (actor.dutiesByScope.get(row.owner_scope_id)?.has("approve_data") ?? false) ||
        (actor.dutiesByScope.get(partitionScopeId)?.has("approve_data") ?? false) ||
        actor.permissions.has("semantics.approve");
      if (!hasDuty) {
        throw new ApplicationError("forbidden", "当前身份缺少数据负责人审批权限。");
      }

      const submitRow = await client.query<{
        actor_user_id: string;
        binding_id: string | null;
        approval_digest: string;
      }>(
        `SELECT actor_user_id, binding_id, approval_digest FROM web.semantic_reviews
         WHERE version_id = $1 AND step = 'submit' ORDER BY created_at DESC LIMIT 1`,
        [versionId],
      );
      const bizRow = await client.query<{ actor_user_id: string; approval_digest: string }>(
        `SELECT actor_user_id, approval_digest FROM web.semantic_reviews
         WHERE version_id = $1 AND step = 'business' AND decision = 'approved' ORDER BY created_at DESC LIMIT 1`,
        [versionId],
      );
      const submit = submitRow.rows[0];
      const biz = bizRow.rows[0];
      if (!submit || !biz || submit.approval_digest !== biz.approval_digest) {
        throw new ApplicationError("conflict", "缺少有效的同摘要业务审批记录，请退回重审。");
      }

      const forbiddenActors = new Set([
        row.created_by,
        row.edited_by,
        submit.actor_user_id,
        biz.actor_user_id,
      ]);

      if (submit.binding_id) {
        const b = (
          await client.query<{
            binding_id: string;
            created_by: string;
            target_hash: string;
            status: string;
            trial_receipt: { passed?: boolean; targetHash?: string } | null;
          }>(
            "SELECT binding_id, created_by, target_hash, status, trial_receipt FROM web.execution_bindings WHERE binding_id = $1 FOR UPDATE",
            [submit.binding_id],
          )
        ).rows[0];
        if (!b) throw new ApplicationError("not_found", "关联的执行绑定不存在。");
        forbiddenActors.add(b.created_by);
        const expectedDigest = computeApprovalDigest({
          versionId,
          contentHash: row.content_hash,
          partitionScopeId,
          bindingId: b.binding_id,
          bindingHash: b.target_hash,
        });
        if (expectedDigest !== submit.approval_digest) {
          throw new ApplicationError("conflict", "执行绑定已在送审后变更，旧审批失效，请重新送审。");
        }
        if (
          !["trial_passed", "approved", "published"].includes(b.status) ||
          !b.trial_receipt?.passed ||
          b.trial_receipt.targetHash !== b.target_hash
        ) {
          throw new ApplicationError(
            "validation_failed",
            "该执行绑定缺少与当前模板摘要一致的通过试算回执，阻断数据审批。",
          );
        }
        await client.query(
          "UPDATE web.execution_bindings SET status = 'approved', updated_at = now() WHERE binding_id = $1",
          [b.binding_id],
        );
      }

      if (forbiddenActors.has(actor.userId)) {
        throw new ApplicationError(
          "forbidden",
          "职责分离要求：数据审批人不得与作者、编辑者、提交者、绑定作者或业务审批人重合。",
        );
      }

      await client.query(
        `INSERT INTO web.semantic_reviews
          (review_id, partition_scope_id, version_id, binding_id, approval_digest, step, decision, actor_user_id, comment)
         VALUES ($1,$2,$3,$4,$5,'data','approved',$6,$7)`,
        [
          randomUUID(),
          partitionScopeId,
          versionId,
          submit.binding_id,
          submit.approval_digest,
          actor.userId,
          input.comment || "",
        ],
      );
      await client.query("UPDATE web.semantic_versions SET status = 'approved' WHERE version_id = $1", [
        versionId,
      ]);
      return { versionId, status: "approved", approvalDigest: submit.approval_digest };
    },
  );
}

/** 审批退回（须附原因，立即令原送审摘要失效，作者修订后重新走完整双审）。 */
export async function returnRevision(
  client: SqlClient,
  actor: SemanticActorContext,
  versionId: string,
  input: { requestKey: string; comment: string },
) {
  if (!input.comment.trim()) {
    throw new ApplicationError("validation_failed", "退回修订必须填写退回原因。");
  }
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "revision.return",
    { versionId, ...input },
    async () => {
      const row = (
        await client.query<{ version_id: string; status: string; owner_scope_id: string }>(
          `SELECT v.version_id, v.status, a.owner_scope_id
           FROM web.semantic_versions v JOIN web.semantic_assets a ON a.asset_id = v.asset_id
           WHERE v.version_id = $1 FOR UPDATE`,
          [versionId],
        )
      ).rows[0];
      if (!row) {
        throw new ApplicationError("not_found", "待退回版本不存在。");
      }
      const ownerScope = (
        await client.query<ScopeRecord>(
          "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
          [row.owner_scope_id],
        )
      ).rows[0];
      assertGovernanceScopeAccess(actor, ownerScope, "退回修订");
      const partitionScopeId = await resolvePartitionForScope(client, actor, ownerScope);
      const canReturn =
        actor.tenantRole === "admin" ||
        actor.permissions.has("semantics.approve") ||
        actor.permissions.has("semantics.publish") ||
        (actor.dutiesByScope.get(row.owner_scope_id)?.has("approve_business") ?? false) ||
        (actor.dutiesByScope.get(row.owner_scope_id)?.has("approve_data") ?? false) ||
        (actor.dutiesByScope.get(row.owner_scope_id)?.has("publish") ?? false) ||
        (actor.dutiesByScope.get(partitionScopeId)?.has("approve_business") ?? false) ||
        (actor.dutiesByScope.get(partitionScopeId)?.has("approve_data") ?? false) ||
        (actor.dutiesByScope.get(partitionScopeId)?.has("publish") ?? false);
      if (!canReturn) {
        throw new ApplicationError("forbidden", "当前身份缺少审批或发布退回权限。");
      }
      if (!["pending_business", "pending_data", "approved"].includes(row.status)) {
        throw new ApplicationError("conflict", "当前版本不处于可退回状态。");
      }
      const submit = (
        await client.query<{ approval_digest: string; binding_id: string | null }>(
          "SELECT approval_digest, binding_id FROM web.semantic_reviews WHERE version_id = $1 AND step = 'submit' ORDER BY created_at DESC LIMIT 1",
          [versionId],
        )
      ).rows[0];

      await client.query(
        `INSERT INTO web.semantic_reviews
          (review_id, partition_scope_id, version_id, binding_id, approval_digest, step, decision, actor_user_id, comment)
         VALUES ($1,$2,$3,$4,$5,'return','returned',$6,$7)`,
        [
          randomUUID(),
          partitionScopeId,
          versionId,
          submit?.binding_id ?? null,
          submit?.approval_digest ?? canonicalHash({ versionId, returned: true }),
          actor.userId,
          input.comment.trim(),
        ],
      );
      await client.query("UPDATE web.semantic_versions SET status = 'returned' WHERE version_id = $1", [
        versionId,
      ]);
      return { versionId, status: "returned" };
    },
  );
}

/**
 * 原子发布（支持稳定全量发布与指定受众灰度发布，严格校验双审批、CAS generation 与幂等键）。
 */
export async function publishApprovedRevision(
  client: SqlClient,
  actor: SemanticActorContext,
  versionId: string,
  input: {
    requestKey: string;
    expectedGeneration: number;
    channel: "stable" | "canary";
    audience?: { userIds?: string[]; scopeIds?: string[]; workspaceIds?: string[] };
    note?: string;
  },
) {
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "revision.publish",
    { versionId, ...input },
    async () => {
      const row = (
        await client.query<{
          version_id: string;
          asset_id: string;
          version_no: number;
          kind: SemanticAssetKind;
          code: string;
          domain: string;
          status: string;
          content_hash: string;
          owner_scope_id: string;
        }>(
          `SELECT v.version_id, v.asset_id, v.version_no, a.kind, a.code, a.domain,
                  v.status, v.content_hash, a.owner_scope_id
           FROM web.semantic_versions v JOIN web.semantic_assets a ON a.asset_id = v.asset_id
           WHERE v.version_id = $1 FOR UPDATE`,
          [versionId],
        )
      ).rows[0];
      if (!row) throw new ApplicationError("not_found", "待发布版本不存在。");
      const ownerScope = (
        await client.query<ScopeRecord>(
          "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
          [row.owner_scope_id],
        )
      ).rows[0];
      assertGovernanceScopeAccess(actor, ownerScope, "发布修订");
      if (row.status !== "approved") {
        throw new ApplicationError("conflict", "只有通过业务与数据双审批的已批准版本才可发布。");
      }

      const partitionScopeId = await resolvePartitionForScope(client, actor, ownerScope);
      const canPublish =
        (actor.dutiesByScope.get(partitionScopeId)?.has("publish") ?? false) ||
        (actor.dutiesByScope.get(row.owner_scope_id)?.has("publish") ?? false) ||
        actor.permissions.has("semantics.publish");
      if (!canPublish) {
        throw new ApplicationError("forbidden", "当前身份缺少语义发布权限。");
      }

      // 核对同 approval_digest 的完整有序两级审批
      const reviews = await client.query<{ step: string; approval_digest: string; binding_id: string | null; actor_user_id: string }>(
        `SELECT step, approval_digest, binding_id, actor_user_id FROM web.semantic_reviews
         WHERE version_id = $1 ORDER BY created_at DESC`,
        [versionId],
      );
      const latestSubmit = reviews.rows.find((r) => r.step === "submit");
      if (!latestSubmit) throw new ApplicationError("conflict", "缺少送审记录。");
      const bizOk = reviews.rows.find(
        (r) => r.step === "business" && r.approval_digest === latestSubmit.approval_digest,
      );
      const dataOk = reviews.rows.find(
        (r) => r.step === "data" && r.approval_digest === latestSubmit.approval_digest,
      );
      if (!bizOk || !dataOk || bizOk.actor_user_id === dataOk.actor_user_id) {
        throw new ApplicationError("conflict", "两级审批记录不完整或已失效，拒绝发布。");
      }

      let bindingEntry: { workspaceId: string; bindingId: string; targetHash: string } | null = null;
      if (latestSubmit.binding_id) {
        const b = (
          await client.query<{ binding_id: string; workspace_id: string; target_hash: string; status: string }>(
            "SELECT binding_id, workspace_id, target_hash, status FROM web.execution_bindings WHERE binding_id = $1 FOR UPDATE",
            [latestSubmit.binding_id],
          )
        ).rows[0];
        if (!b || !["approved", "published"].includes(b.status)) {
          throw new ApplicationError("conflict", "关联执行绑定尚未获准。");
        }
        const expectedDigest = computeApprovalDigest({
          versionId,
          contentHash: row.content_hash,
          partitionScopeId,
          bindingId: b.binding_id,
          bindingHash: b.target_hash,
        });
        if (expectedDigest !== latestSubmit.approval_digest) {
          throw new ApplicationError("conflict", "绑定模板摘要已漂移，请重新审批。");
        }
        bindingEntry = { workspaceId: b.workspace_id, bindingId: b.binding_id, targetHash: b.target_hash };
      }

      // 灰度受众成员校验：确保指定成员/范围属于当前租户
      const audience = input.channel === "canary" ? input.audience || {} : { kind: "all" };
      if (input.channel === "canary") {
        const uIds = input.audience?.userIds || [];
        const sIds = input.audience?.scopeIds || [];
        const wIds = input.audience?.workspaceIds || [];
        if (uIds.length === 0 && sIds.length === 0 && wIds.length === 0) {
          throw new ApplicationError("validation_failed", "灰度发布必须显式指定受众成员、部门或工作区。");
        }
        if (uIds.length > 0) {
          const valid = await client.query<{ user_id: string }>(
            "SELECT user_id FROM web.tenant_member WHERE tenant_id = $1 AND user_id = ANY($2::uuid[]) AND status = 'active'",
            [actor.tenantId, uIds],
          );
          if (valid.rows.length !== new Set(uIds).size) {
            throw new ApplicationError("validation_failed", "灰度受众包含非当前租户或已停用成员。");
          }
        }
        if (sIds.length > 0) {
          const validScopes = await client.query<{ scope_id: string }>(
            "SELECT scope_id FROM web.semantic_scopes WHERE tenant_id = $1 AND scope_id = ANY($2::uuid[]) AND status = 'active'",
            [actor.tenantId, sIds],
          );
          if (validScopes.rows.length !== new Set(sIds).size) {
            throw new ApplicationError("validation_failed", "灰度受众包含非当前租户或已停用部门/作用域。");
          }
        }
        if (wIds.length > 0) {
          const validWs = await client.query<{ id: string }>(
            "SELECT id FROM web.workspace WHERE tenant_id = $1 AND id = ANY($2::uuid[]) AND status = 'active'",
            [actor.tenantId, wIds],
          );
          if (validWs.rows.length !== new Set(wIds).size) {
            throw new ApplicationError("validation_failed", "灰度受众包含非当前租户或已停用工作区。");
          }
        }
      }

      // 锁定分区发布指针并执行 CAS 校验
      await client.query(
        "INSERT INTO web.semantic_release_head (partition_scope_id, generation) VALUES ($1, 0) ON CONFLICT (partition_scope_id) DO NOTHING",
        [partitionScopeId],
      );
      const head = (
        await client.query<{
          stable_release_id: string | null;
          canary_release_id: string | null;
          generation: string;
        }>(
          "SELECT stable_release_id, canary_release_id, generation FROM web.semantic_release_head WHERE partition_scope_id = $1 FOR UPDATE",
          [partitionScopeId],
        )
      ).rows[0];
      if (Number(head.generation) !== input.expectedGeneration) {
        throw new ApplicationError("conflict", "发布状态已更新。请刷新并重新确认发布范围。");
      }

      const baseReleaseId =
        input.channel === "canary" ? head.canary_release_id || head.stable_release_id : head.stable_release_id;
      let baseAssets: Record<string, PartitionManifest["assets"][string]> = {};
      if (baseReleaseId) {
        const prev = await client.query<{ manifest: PartitionManifest }>(
          "SELECT manifest FROM web.semantic_release WHERE release_id = $1",
          [baseReleaseId],
        );
        baseAssets = { ...(prev.rows[0]?.manifest?.assets || {}) };
      }

      const prevBindings =
        baseAssets[row.asset_id]?.versionId === row.version_id
          ? { ...(baseAssets[row.asset_id]?.bindings || {}) }
          : {};
      if (bindingEntry) {
        prevBindings[bindingEntry.workspaceId] = {
          bindingId: bindingEntry.bindingId,
          targetHash: bindingEntry.targetHash,
        };
      }
      baseAssets[row.asset_id] = {
        assetId: row.asset_id,
        versionId: row.version_id,
        versionNo: row.version_no,
        kind: row.kind,
        code: row.code,
        domain: row.domain,
        contentHash: row.content_hash,
        bindings: prevBindings,
      };

      const nextGen = Number(head.generation) + 1;
      const manifest: PartitionManifest = { schemaVersion: 1, assets: baseAssets };
      const manifestHash = canonicalHash(manifest);
      const releaseId = randomUUID();
      await client.query(
        `INSERT INTO web.semantic_release
          (release_id, partition_scope_id, generation, channel, parent_release_id, manifest, manifest_hash, audience, note, published_by)
         VALUES ($1,$2,$3,$4,$5,$6::jsonb,$7,$8::jsonb,$9,$10)`,
        [
          releaseId,
          partitionScopeId,
          nextGen,
          input.channel,
          baseReleaseId,
          JSON.stringify(manifest),
          manifestHash,
          JSON.stringify(audience),
          input.note || `${input.channel === "canary" ? "灰度" : "稳定"}发布 ${row.code} v${row.version_no}`,
          actor.userId,
        ],
      );

      if (input.channel === "stable") {
        await client.query(
          `UPDATE web.semantic_release_head
           SET stable_release_id = $2, generation = $3, updated_at = now()
           WHERE partition_scope_id = $1`,
          [partitionScopeId, releaseId, nextGen],
        );
        await client.query(
          "UPDATE web.semantic_versions SET status = 'superseded' WHERE asset_id = $1 AND version_id <> $2 AND status = 'published'",
          [row.asset_id, row.version_id],
        );
        await client.query("UPDATE web.semantic_versions SET status = 'published' WHERE version_id = $1", [
          row.version_id,
        ]);
        await client.query(
          "UPDATE web.semantic_assets SET lifecycle = 'active', open_draft_id = NULL, updated_at = now() WHERE asset_id = $1",
          [row.asset_id],
        );
      } else {
        await client.query(
          `UPDATE web.semantic_release_head
           SET canary_release_id = $2, canary_audience = $3::jsonb, generation = $4, updated_at = now()
           WHERE partition_scope_id = $1`,
          [partitionScopeId, releaseId, JSON.stringify(audience), nextGen],
        );
        // 灰度发布保持版本状态为 approved，允许验收后直接晋升 stable，同时激活资产以便灰度受众投影可见
        await client.query(
          "UPDATE web.semantic_assets SET lifecycle = 'active', updated_at = now() WHERE asset_id = $1",
          [row.asset_id],
        );
      }
      if (bindingEntry) {
        await client.query(
          "UPDATE web.execution_bindings SET status = 'published', updated_at = now() WHERE binding_id = $1",
          [bindingEntry.bindingId],
        );
      }

      return {
        releaseId,
        partitionScopeId,
        generation: nextGen,
        channel: input.channel,
        manifestHash,
        bindingId: bindingEntry?.bindingId ?? null,
      };
    },
  );
}

/** 显式回滚至历史发布（生成新的单调代次发布事件，保留完整历史，可选清空灰度指针）。 */
export async function rollbackPartitionRelease(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    requestKey: string;
    partitionScopeId: string;
    targetReleaseId: string;
    expectedGeneration: number;
    clearCanary?: boolean;
    reason: string;
  },
) {
  const partScope = (
    await client.query<ScopeRecord>(
      "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
      [input.partitionScopeId],
    )
  ).rows[0];
  assertGovernanceScopeAccess(actor, partScope, "回滚发布");
  const canRollback =
    actor.permissions.has("semantics.publish") ||
    actor.tenantRole === "admin" ||
    (actor.dutiesByScope.get(input.partitionScopeId)?.has("publish") ?? false);
  if (!canRollback) {
    throw new ApplicationError("forbidden", "当前身份缺少语义发布回滚权限。");
  }
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "release.rollback",
    input,
    async () => {
      const head = (
        await client.query<{
          stable_release_id: string | null;
          canary_release_id: string | null;
          generation: string;
        }>(
          "SELECT stable_release_id, canary_release_id, generation FROM web.semantic_release_head WHERE partition_scope_id = $1 FOR UPDATE",
          [input.partitionScopeId],
        )
      ).rows[0];
      if (!head) throw new ApplicationError("not_found", "分区发布指针不存在。");
      if (Number(head.generation) !== input.expectedGeneration) {
        throw new ApplicationError("conflict", "发布状态已更新。请刷新并重新确认回滚目标。");
      }

      const target = (
        await client.query<{ release_id: string; manifest: PartitionManifest; manifest_hash: string }>(
          "SELECT release_id, manifest, manifest_hash FROM web.semantic_release WHERE release_id = $1 AND partition_scope_id = $2",
          [input.targetReleaseId, input.partitionScopeId],
        )
      ).rows[0];
      if (!target) throw new ApplicationError("not_found", "目标历史发布不存在。");

      const revoked = await client.query<{ revocation_id: string }>(
        "SELECT revocation_id FROM web.semantic_revocation WHERE target_kind = 'release' AND target_id = $1 LIMIT 1",
        [target.release_id],
      );
      if (revoked.rows.length > 0) {
        throw new ApplicationError("conflict", "目标历史发布已被撤销，不能作为回滚目标。");
      }

      const nextGen = Number(head.generation) + 1;
      const newReleaseId = randomUUID();
      await client.query(
        `INSERT INTO web.semantic_release
          (release_id, partition_scope_id, generation, channel, parent_release_id, manifest, manifest_hash, audience, note, published_by)
         VALUES ($1,$2,$3,'stable',$4,$5::jsonb,$6,'{"kind":"all"}'::jsonb,$7,$8)`,
        [
          newReleaseId,
          input.partitionScopeId,
          nextGen,
          head.stable_release_id,
          JSON.stringify(target.manifest),
          target.manifest_hash,
          `回滚至历史发布 ${target.release_id}：${input.reason}`,
          actor.userId,
        ],
      );
      await client.query(
        `UPDATE web.semantic_release_head
         SET stable_release_id = $2,
             canary_release_id = CASE WHEN $4 THEN NULL ELSE canary_release_id END,
             canary_audience = CASE WHEN $4 THEN '{}'::jsonb ELSE canary_audience END,
             generation = $3,
             updated_at = now()
         WHERE partition_scope_id = $1`,
        [input.partitionScopeId, newReleaseId, nextGen, Boolean(input.clearCanary)],
      );

      return {
        releaseId: newReleaseId,
        restoredFromReleaseId: target.release_id,
        generation: nextGen,
        manifestHash: target.manifest_hash,
      };
    },
  );
}

/** 显式撤销发布、绑定、资产或版本（撤销后在途/历史 Run 实时复核即被拦截）。 */
export async function revokeSemanticTarget(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    requestKey: string;
    partitionScopeId: string;
    targetKind: "release" | "binding" | "asset" | "version";
    targetId: string;
    reason: string;
  },
) {
  const partScope = (
    await client.query<ScopeRecord>(
      "SELECT scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name FROM web.semantic_scopes WHERE scope_id = $1",
      [input.partitionScopeId],
    )
  ).rows[0];
  assertGovernanceScopeAccess(actor, partScope, "撤销目标");
  const canRevoke =
    actor.permissions.has("semantics.publish") ||
    actor.tenantRole === "admin" ||
    (actor.dutiesByScope.get(input.partitionScopeId)?.has("publish") ?? false);
  if (!canRevoke) {
    throw new ApplicationError("forbidden", "当前身份缺少语义撤销权限。");
  }
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "semantic.revoke",
    input,
    async () => {
      // 核验被撤销目标确实归属当前分区与租户/工作区，禁止跨租户注入撤销记录
      if (input.targetKind === "binding") {
        const b = await client.query<{ binding_id: string }>(
          "SELECT binding_id FROM web.execution_bindings WHERE binding_id = $1 AND tenant_id = $2 AND workspace_id = $3",
          [input.targetId, actor.tenantId, actor.workspaceId],
        );
        if (!b.rows[0]) throw new ApplicationError("not_found", "待撤销的执行绑定不存在。");
      } else if (input.targetKind === "release") {
        const r = await client.query<{ release_id: string }>(
          "SELECT release_id FROM web.semantic_release WHERE release_id = $1 AND partition_scope_id = $2",
          [input.targetId, input.partitionScopeId],
        );
        if (!r.rows[0]) throw new ApplicationError("not_found", "待撤销的发布记录不存在。");
      } else if (input.targetKind === "asset") {
        const a = await client.query<{ owner_tenant_id: string | null; owner_kind: SemanticScopeKind }>(
          `SELECT os.tenant_id AS owner_tenant_id, os.kind AS owner_kind
           FROM web.semantic_assets a
           JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
           WHERE a.asset_id = $1`,
          [input.targetId],
        );
        const row = a.rows[0];
        if (
          !row ||
          (partScope.kind === "platform" ? row.owner_kind !== "platform" : row.owner_tenant_id !== actor.tenantId)
        ) {
          throw new ApplicationError("not_found", "待撤销的语义资产不存在。");
        }
      } else if (input.targetKind === "version") {
        const v = await client.query<{ owner_tenant_id: string | null; owner_kind: SemanticScopeKind }>(
          `SELECT os.tenant_id AS owner_tenant_id, os.kind AS owner_kind
           FROM web.semantic_versions v
           JOIN web.semantic_assets a ON a.asset_id = v.asset_id
           JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
           WHERE v.version_id = $1`,
          [input.targetId],
        );
        const row = v.rows[0];
        if (
          !row ||
          (partScope.kind === "platform" ? row.owner_kind !== "platform" : row.owner_tenant_id !== actor.tenantId)
        ) {
          throw new ApplicationError("not_found", "待撤销的语义版本不存在。");
        }
      }

      const revocationId = randomUUID();
      await client.query(
        `INSERT INTO web.semantic_revocation
          (revocation_id, partition_scope_id, target_kind, target_id, reason, revoked_by)
         VALUES ($1,$2,$3,$4,$5,$6)`,
        [
          revocationId,
          input.partitionScopeId,
          input.targetKind,
          input.targetId,
          input.reason,
          actor.userId,
        ],
      );
      if (input.targetKind === "binding") {
        await client.query(
          "UPDATE web.execution_bindings SET status = 'revoked', updated_at = now() WHERE binding_id = $1 AND workspace_id = $2",
          [input.targetId, actor.workspaceId],
        );
      } else if (input.targetKind === "release") {
        await client.query(
          `UPDATE web.semantic_release_head
           SET stable_release_id = CASE WHEN stable_release_id = $2 THEN NULL ELSE stable_release_id END,
               canary_release_id = CASE WHEN canary_release_id = $2 THEN NULL ELSE canary_release_id END,
               canary_audience = CASE WHEN canary_release_id = $2 THEN '{}'::jsonb ELSE canary_audience END,
               updated_at = now()
           WHERE partition_scope_id = $1`,
          [input.partitionScopeId, input.targetId],
        );
      }
      return { revocationId, targetKind: input.targetKind, targetId: input.targetId };
    },
  );
}

/** 列出当前租户相关分区的发布头与发布历史，供管理台预览与回滚选择。 */
export async function listPartitionReleases(client: SqlClient, actor: SemanticActorContext) {
  const partitions = await client.query<{
    scope_id: string;
    kind: string;
    display_name: string;
    stable_release_id: string | null;
    canary_release_id: string | null;
    canary_audience: Record<string, unknown>;
    generation: string | null;
  }>(
    `SELECT s.scope_id, s.kind, s.display_name,
            h.stable_release_id, h.canary_release_id, h.canary_audience, h.generation
     FROM web.semantic_scopes s
     LEFT JOIN web.semantic_release_head h ON h.partition_scope_id = s.scope_id
     WHERE s.status = 'active' AND (s.kind = 'platform' OR (s.kind = 'tenant' AND s.tenant_id = $1))
     ORDER BY CASE s.kind WHEN 'platform' THEN 1 ELSE 2 END`,
    [actor.tenantId],
  );
  const scopeIds = partitions.rows.map((p) => p.scope_id);
  const history =
    scopeIds.length > 0
      ? await client.query<{
          release_id: string;
          partition_scope_id: string;
          generation: string;
          channel: string;
          manifest_hash: string;
          audience: Record<string, unknown>;
          note: string;
          published_by: string;
          published_at: string;
          revoked: boolean;
        }>(
          `SELECT r.release_id, r.partition_scope_id, r.generation, r.channel, r.manifest_hash,
                  r.audience, r.note, r.published_by, r.published_at,
                  EXISTS (SELECT 1 FROM web.semantic_revocation rv WHERE rv.target_kind = 'release' AND rv.target_id = r.release_id) AS revoked
           FROM web.semantic_release r
           WHERE r.partition_scope_id = ANY($1::uuid[])
           ORDER BY r.published_at DESC, r.generation DESC
           LIMIT 50`,
          [scopeIds],
        )
      : { rows: [] };

  return {
    partitions: partitions.rows.map((p) => ({
      partitionScopeId: p.scope_id,
      kind: p.kind,
      displayName: p.display_name,
      stableReleaseId: p.stable_release_id,
      canaryReleaseId: p.canary_release_id,
      canaryAudience: p.canary_audience || {},
      generation: Number(p.generation || 0),
    })),
    releases: history.rows.map((r) => ({
      releaseId: r.release_id,
      partitionScopeId: r.partition_scope_id,
      generation: Number(r.generation),
      channel: r.channel,
      manifestHash: r.manifest_hash,
      audience: r.audience,
      note: r.note,
      publishedBy: r.published_by,
      publishedAt: r.published_at,
      revoked: r.revoked,
    })),
  };
}
