import "server-only";
import type { SqlClient } from "../../platform/db";
import { ApplicationError } from "../../platform/errors";
import type { SemanticActorContext, SemanticAssetKind, VisibleAssetRecord } from "./types";
import { canonicalHash, normalizeAlias } from "./types";
import { getWorkspaceBinding } from "./bindings";
import { createOrUpdateDraft, reviewRevision, submitRevision } from "./governance";
import { ensureScope, projectVisiblePublishedAssets, resolvePartitionReleases } from "./visibility";

/** 计算紧邻前一个等长左闭右开日期窗口 [start, end) -> previousEqualWindow。 */
function computePreviousEqualWindow(
  start?: string,
  end?: string,
): { start: string; end: string } | null {
  if (!start || !end) return null;
  const s = new Date(`${start}T00:00:00Z`);
  const e = new Date(`${end}T00:00:00Z`);
  if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime()) || e <= s) return null;
  const diffMs = e.getTime() - s.getTime();
  const prevStart = new Date(s.getTime() - diffMs);
  return {
    start: prevStart.toISOString().slice(0, 10),
    end: start,
  };
}

/** 计算单个资产与自然语言问题/检索词的相关度得分与匹配原因。 */
function scoreAssetMatch(
  asset: VisibleAssetRecord,
  queryRaw: string,
): { score: number; reason: "code" | "alias" | "name" | "summary" | null } {
  const q = queryRaw.trim();
  if (!q) return { score: 1, reason: "name" };
  const qLower = q.toLowerCase();
  const qNorm = normalizeAlias(q);

  if (asset.code.toLowerCase() === qLower) return { score: 120, reason: "code" };
  if (normalizeAlias(asset.name) === qNorm) return { score: 110, reason: "name" };
  for (const al of asset.aliases) {
    if (al.normalized === qNorm) return { score: 105, reason: "alias" };
  }
  // 句子包含精确别名或名称（面向自然语言提问如「上月销售额是多少」）
  for (const al of asset.aliases) {
    if (al.normalized.length >= 2 && qNorm.includes(al.normalized)) {
      return { score: 90 + Math.min(al.normalized.length, 10), reason: "alias" };
    }
  }
  if (normalizeAlias(asset.name).length >= 2 && qNorm.includes(normalizeAlias(asset.name))) {
    return { score: 85, reason: "name" };
  }
  if (asset.code.toLowerCase().includes(qLower)) return { score: 75, reason: "code" };
  for (const al of asset.aliases) {
    if (al.normalized.includes(qNorm) && qNorm.length >= 2) return { score: 70, reason: "alias" };
  }
  if (asset.name.toLowerCase().includes(qLower)) return { score: 65, reason: "name" };
  if (asset.summary.toLowerCase().includes(qLower)) return { score: 45, reason: "summary" };

  // 拆词匹配（支持空格或中文常用关键词切分）
  const tokens = qLower
    .split(/[\s,，。？?、/]+/)
    .map((t) => normalizeAlias(t))
    .filter((t) => t.length >= 2);
  let hits = 0;
  const hay = normalizeAlias(`${asset.name} ${asset.code} ${asset.summary} ${asset.aliases.map((a) => a.text).join(" ")}`);
  for (const tok of tokens) {
    if (hay.includes(tok)) hits += 1;
  }
  if (hits > 0) return { score: 25 + hits * 12, reason: "summary" };
  return { score: 0, reason: null };
}

/** 将可见资产精简为上下文注入/搜索列表 DTO（绝不暴露无权资产或连接凭据）。 */
function toSummaryDto(a: VisibleAssetRecord, matchReason?: string | null) {
  return {
    assetId: a.assetId,
    versionId: a.versionId,
    versionNo: a.versionNo,
    kind: a.kind,
    code: a.code,
    domain: a.domain,
    name: a.name,
    summary: a.summary,
    unit: a.unit,
    ownerScopeKind: a.ownerScopeKind,
    usageScopeKind: a.usageScopeKind,
    usageScopeName: a.usageScopeName,
    aliases: a.aliases.map((al) => al.text),
    eventTimeField:
      typeof a.definition.eventTimeField === "string" ? a.definition.eventTimeField : null,
    grain: typeof a.definition.grain === "string" ? a.definition.grain : null,
    additivity: typeof a.definition.additivity === "string" ? a.definition.additivity : null,
    allowedDimensions: Array.isArray(a.definition.allowedDimensions)
      ? a.definition.allowedDimensions
      : [],
    hasBinding: a.publishedBindingId !== null,
    canQuery: a.canQuery,
    ...(matchReason ? { matchReason } : {}),
  };
}

/** 1. Run 受理钉住当前生效语义清单（/api/internal/semantic/manifest）。 */
export async function opManifest(client: SqlClient, actor: SemanticActorContext) {
  const resolved = await resolvePartitionReleases(client, actor);
  return {
    hasRegistry: resolved.pins.length > 0,
    pins: resolved.pins,
    manifestHash: resolved.manifestHash,
    runFacts: {
      tenantId: actor.tenantId,
      tenantName: actor.tenantName,
      workspaceId: actor.workspaceId,
      workspaceName: actor.workspaceName,
      timezone: actor.timezone,
      departments: actor.departmentKeys,
    },
  };
}

/**
 * 2. 首次业务模型步骤上下文投影（/api/internal/semantic/context）：
 * 带入全部可见共享已发布术语，并按问题补入至多 8 项最相关的可见实体与指标摘要。
 */
export async function opContext(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { question: string; pinnedReleaseIds?: readonly string[]; maxMatched?: number },
) {
  const maxMatched = Math.min(Math.max(input.maxMatched ?? 8, 1), 8);
  const { pins, manifestHash, assets } = await projectVisiblePublishedAssets(client, actor, {
    pinnedReleaseIds: input.pinnedReleaseIds,
  });
  const terms = assets.filter((a) => a.kind === "term").map((a) => toSummaryDto(a));
  const entitiesAndMetrics = assets
    .filter((a) => a.kind === "entity" || a.kind === "metric")
    .map((a) => ({ asset: a, match: scoreAssetMatch(a, input.question) }))
    .filter((x) => x.match.score > 0)
    .sort((a, b) => b.match.score - a.match.score || a.asset.code.localeCompare(b.asset.code))
    .slice(0, maxMatched)
    .map((x) => toSummaryDto(x.asset, x.match.reason));

  return {
    pins,
    manifestHash,
    terms,
    matchedAssets: entitiesAndMetrics,
    totalVisibleMetrics: assets.filter((a) => a.kind === "metric").length,
    totalVisibleEntities: assets.filter((a) => a.kind === "entity").length,
    sourceRefs: [
      ...terms.map((t) => ({ kind: "semantic_definition", assetId: t.assetId, versionId: t.versionId })),
      ...entitiesAndMetrics.map((m) => ({
        kind: "semantic_definition",
        assetId: m.assetId,
        versionId: m.versionId,
      })),
    ],
  };
}

/** 3. 专用检索模式仅返回非个人已发布共享词表（/api/internal/semantic/glossary）。 */
export async function opGlossary(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { pinnedReleaseIds?: readonly string[] },
) {
  const { pins, manifestHash, assets } = await projectVisiblePublishedAssets(client, actor, {
    pinnedReleaseIds: input.pinnedReleaseIds,
    sharedGlossaryOnly: true,
  });
  return {
    pins,
    manifestHash,
    terms: assets.map((a) => toSummaryDto(a)),
  };
}

/** 4. 授权目录分页检索（/api/internal/semantic/search，默认 12 项，上限 50 项）。 */
export async function opSearch(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    query: string;
    kinds?: readonly SemanticAssetKind[];
    domain?: string;
    scopeFilter?: string;
    offset?: number;
    limit?: number;
    pinnedReleaseIds?: readonly string[];
  },
) {
  const limit = Math.min(Math.max(input.limit ?? 12, 1), 50);
  const offset = Math.max(input.offset ?? 0, 0);
  const { pins, manifestHash, assets } = await projectVisiblePublishedAssets(client, actor, {
    pinnedReleaseIds: input.pinnedReleaseIds,
    kinds: input.kinds,
    domain: input.domain,
  });

  const filtered = assets
    .filter((a) => {
      if (!input.scopeFilter || input.scopeFilter === "all") return true;
      if (input.scopeFilter === "shared") return a.usageScopeKind !== "personal";
      if (input.scopeFilter === "personal") return a.usageScopeKind === "personal";
      return a.usageScopeKind === input.scopeFilter || a.ownerScopeKind === input.scopeFilter;
    })
    .map((a) => ({ asset: a, match: scoreAssetMatch(a, input.query) }))
    .filter((x) => !input.query.trim() || x.match.score > 0)
    .sort((a, b) => b.match.score - a.match.score || a.asset.code.localeCompare(b.asset.code));

  const page = filtered.slice(offset, offset + limit);
  const nextOffset = offset + page.length < filtered.length ? offset + page.length : null;
  return {
    pins,
    manifestHash,
    total: filtered.length,
    items: page.map((x) => toSummaryDto(x.asset, x.match.reason)),
    nextOffset,
  };
}

/** 5. 读取固定清单中单个可见资产的完整定义、别名与可见依赖（/api/internal/semantic/definition）。 */
export async function opDefinition(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { assetId: string; versionId?: string; pinnedReleaseIds?: readonly string[] },
) {
  const { assets } = await projectVisiblePublishedAssets(client, actor, {
    pinnedReleaseIds: input.pinnedReleaseIds,
  });
  const visibleMap = new Map(assets.map((a) => [a.assetId, a]));
  const target = visibleMap.get(input.assetId);
  if (!target || (input.versionId && target.versionId !== input.versionId)) {
    throw new ApplicationError("not_found", "当前范围不存在或无权查看该语义定义。");
  }

  const relRows = await client.query<{ target_asset_id: string; relation_role: string; rules: Record<string, unknown> }>(
    "SELECT target_asset_id, relation_role, rules FROM web.semantic_relations WHERE source_version_id = $1",
    [target.versionId],
  );
  // 严格过滤无权目标资产，绝不通过关系边泄露未授权资产名称或存在性
  const visibleRelations = relRows.rows
    .map((r) => {
      const dest = visibleMap.get(r.target_asset_id);
      if (!dest) return null;
      return {
        role: r.relation_role,
        assetId: dest.assetId,
        versionId: dest.versionId,
        kind: dest.kind,
        code: dest.code,
        name: dest.name,
        rules: r.rules,
      };
    })
    .filter((x): x is NonNullable<typeof x> => x !== null);

  return {
    ...toSummaryDto(target),
    responsibleRef: target.responsibleRef,
    sourceId: target.sourceId,
    sourceLocation: target.sourceLocation,
    definition: target.definition,
    contentHash: target.contentHash,
    publishedBindingId: target.publishedBindingId,
    publishedBindingHash: target.publishedBindingHash,
    relations: visibleRelations,
  };
}

/**
 * 6. 全量可见集合语义解析与同名消歧（/api/internal/semantic/resolve）：
 * 在完整可见集合（不受 top-8 或分页截断）上展开术语 denotes 与指标别名，严格区分：
 * - `resolved`（唯一指标 + 有查询权 + 有已发布本地绑定 + 参数完整）
 * - `needs_clarification`（多个同等可见候选，返回 ≤3 项供 Chat 选择卡呈现）
 * - `query_forbidden`（可见定义但缺少 semantics.query 权限）
 * - `unavailable_binding`（可见定义且有查询权但当前工作区未配置已发布绑定）
 * - `needs_parameters`（缺少必填时间窗口 start / end 或含非法维度/筛选）
 * - `no_match`（当前授权目录无匹配指标）
 */
export async function opResolve(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    mention: string;
    metricId?: string | null;
    dimensions?: readonly string[];
    parameters?: {
      start?: string;
      end?: string;
      group_by?: string;
      filters?: Record<string, unknown>;
    };
    historicalAsOf?: string | null;
    pinnedReleaseIds?: readonly string[];
  },
) {
  const { pins, manifestHash, assets } = await projectVisiblePublishedAssets(client, actor, {
    pinnedReleaseIds: input.pinnedReleaseIds,
  });
  const metrics = assets.filter((a) => a.kind === "metric");
  const metricById = new Map(metrics.map((m) => [m.assetId, m]));
  const terms = assets.filter((a) => a.kind === "term");

  let candidates: VisibleAssetRecord[] = [];
  if (input.metricId) {
    const exact = metricById.get(input.metricId);
    if (!exact) {
      return {
        status: "no_match" as const,
        pins,
        manifestHash,
        message: "当前范围没有可查询的目标指标定义。",
      };
    }
    candidates = [exact];
  } else {
    const qNorm = normalizeAlias(input.mention);
    const candidateMap = new Map<string, { asset: VisibleAssetRecord; score: number }>();

    // 第一步：检查命中术语的 denotes 关系展开到所有可见指标
    const matchedTerms = terms
      .map((t) => ({ term: t, m: scoreAssetMatch(t, input.mention) }))
      .filter((x) => x.m.score >= 85);
    if (matchedTerms.length > 0) {
      const termVerIds = matchedTerms.map((x) => x.term.versionId);
      const denotesRows = await client.query<{ source_version_id: string; target_asset_id: string }>(
        `SELECT source_version_id, target_asset_id FROM web.semantic_relations
         WHERE source_version_id = ANY($1::uuid[]) AND relation_role = 'denotes'`,
        [termVerIds],
      );
      const termScoreMap = new Map(matchedTerms.map((x) => [x.term.versionId, x.m.score]));
      for (const rel of denotesRows.rows) {
        const metric = metricById.get(rel.target_asset_id);
        if (!metric) continue;
        const s = termScoreMap.get(rel.source_version_id) || 85;
        const prev = candidateMap.get(metric.assetId);
        if (!prev || s > prev.score) candidateMap.set(metric.assetId, { asset: metric, score: s });
      }
    }

    // 第二步：直接匹配可见指标的名称、业务键与别名
    for (const metric of metrics) {
      const m = scoreAssetMatch(metric, input.mention);
      if (m.score >= 65) {
        const prev = candidateMap.get(metric.assetId);
        if (!prev || m.score > prev.score) {
          candidateMap.set(metric.assetId, { asset: metric, score: m.score });
        }
      }
    }

    const sorted = [...candidateMap.values()].sort(
      (a, b) => b.score - a.score || a.asset.code.localeCompare(b.asset.code),
    );
    if (sorted.length > 0) {
      // 若有显著高于其他项的精确正式名称/业务键命中（差距 >= 15 分，且不是共享歧义别名如“销售额”），优先收窄
      const topScore = sorted[0].score;
      const topGroup = sorted.filter((x) => x.score >= topScore - 10);
      // 检查是否唯一命中某精确非歧义首选名称
      const exactPreferred = topGroup.filter(
        (x) =>
          normalizeAlias(x.asset.name) === qNorm ||
          x.asset.code.toLowerCase() === input.mention.trim().toLowerCase(),
      );
      candidates =
        exactPreferred.length === 1
          ? [exactPreferred[0].asset]
          : topGroup.map((x) => x.asset);
    }
  }

  if (candidates.length === 0) {
    return {
      status: "no_match" as const,
      pins,
      manifestHash,
      message: `当前范围没有可查询的「${input.mention}」口径。请调整问题或联系指标维护者。`,
    };
  }

  // 多候选竞争：在原轮次触发澄清选择卡（最多 3 项，均已通过可见性裁剪）
  if (candidates.length > 1) {
    return {
      status: "needs_clarification" as const,
      pins,
      manifestHash,
      mention: input.mention,
      prompt: `找到多个「${input.mention}」口径，请选择本次查询的口径。`,
      choices: candidates.slice(0, 3).map((c) => ({
        choiceId: `${c.assetId}:${c.versionId}`,
        assetId: c.assetId,
        versionId: c.versionId,
        versionNo: c.versionNo,
        code: c.code,
        name: c.name,
        summary: c.summary,
        unit: c.unit,
        displayUnit: typeof c.definition.displayUnit === "string" ? c.definition.displayUnit : c.unit,
        eventTimeField:
          typeof c.definition.eventTimeField === "string" ? c.definition.eventTimeField : "",
        usageScopeName: c.usageScopeName,
        hasBinding: c.publishedBindingId !== null,
        canQuery: c.canQuery,
      })),
    };
  }

  const chosen = candidates[0];
  // 校验查询许可（可读定义与可执行查询独立管控）
  if (!actor.permissions.has("semantics.query")) {
    return {
      status: "query_forbidden" as const,
      pins,
      manifestHash,
      metric: toSummaryDto(chosen),
      message: `当前身份仅可查阅「${chosen.name}」口径定义，缺少正式指标查询权限（semantics.query）。`,
    };
  }
  if (!chosen.publishedBindingId || !chosen.publishedBindingHash) {
    return {
      status: "unavailable_binding" as const,
      pins,
      manifestHash,
      metric: toSummaryDto(chosen),
      definition: chosen.definition,
      message: `「${chosen.name}」当前工作区尚未配置已发布的正式执行绑定，暂时无法正式取数。`,
    };
  }

  // 校验允许维度与业务期间参数
  const allowedDims = Array.isArray(chosen.definition.allowedDimensions)
    ? (chosen.definition.allowedDimensions as string[])
    : ["total"];
  const requestedGroup =
    input.parameters?.group_by ||
    (input.dimensions && input.dimensions.length > 0 ? input.dimensions[0] : "total");
  if (!allowedDims.includes(requestedGroup)) {
    return {
      status: "needs_parameters" as const,
      pins,
      manifestHash,
      metric: toSummaryDto(chosen),
      missingFields: ["group_by"],
      allowedDimensions: allowedDims,
      message: `「${chosen.name}」不支持按维度「${requestedGroup}」分组，可选维度：${allowedDims.join("、")}。`,
    };
  }

  const start = input.parameters?.start;
  const end = input.parameters?.end;
  if (!start || !end) {
    return {
      status: "needs_parameters" as const,
      pins,
      manifestHash,
      metric: toSummaryDto(chosen),
      missingFields: [!start ? "start" : null, !end ? "end" : null].filter(Boolean),
      allowedDimensions: allowedDims,
      message: `查询「${chosen.name}」需要明确的左闭右开业务日期区间 [start, end)。`,
    };
  }

  const binding = await getWorkspaceBinding(client, actor, chosen.publishedBindingId, true);
  return {
    status: "resolved" as const,
    pins,
    manifestHash,
    metric: {
      ...toSummaryDto(chosen),
      definition: chosen.definition,
      contentHash: chosen.contentHash,
    },
    binding: {
      bindingId: binding.binding_id,
      mode: binding.mode,
      connectionId: binding.connection_id,
      targetHash: binding.target_hash,
      paramSchema: binding.param_schema,
      resultSchema: binding.result_schema,
      accessRequirements: binding.access_requirements,
    },
    resolvedParameters: {
      start,
      end,
      timezone:
        typeof chosen.definition.timezone === "string"
          ? chosen.definition.timezone
          : actor.timezone,
      group_by: requestedGroup,
      filters: input.parameters?.filters || {},
    },
    previousEqualWindow: computePreviousEqualWindow(start, end),
    historicalAsOf: input.historicalAsOf ?? null,
  };
}

/** 7. 执行前/执行后绑定与授权复核（/api/internal/semantic/binding）。 */
export async function opBinding(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    assetId: string;
    versionId: string;
    bindingId: string;
    pinnedReleaseIds?: readonly string[];
  },
) {
  if (!actor.permissions.has("semantics.query")) {
    throw new ApplicationError("forbidden", "当前身份缺少正式指标查询权限。");
  }
  const { assets } = await projectVisiblePublishedAssets(client, actor, {
    pinnedReleaseIds: input.pinnedReleaseIds,
  });
  const asset = assets.find((a) => a.assetId === input.assetId && a.versionId === input.versionId);
  if (!asset) {
    throw new ApplicationError("forbidden", "目标指标版本已失权、归档或不在当前有效清单中。");
  }
  const binding = await getWorkspaceBinding(client, actor, input.bindingId, true);
  if (binding.version_id !== input.versionId) {
    throw new ApplicationError("conflict", "执行绑定与所选指标版本不匹配。");
  }
  return {
    allowed: true,
    asset: toSummaryDto(asset),
    binding: {
      bindingId: binding.binding_id,
      versionId: binding.version_id,
      mode: binding.mode,
      connectionId: binding.connection_id,
      sqlBody: binding.sql_body,
      targetHash: binding.target_hash,
      paramSchema: binding.param_schema,
      resultSchema: binding.result_schema,
      accessRequirements: binding.access_requirements,
    },
  };
}

/** 8. 批量复核历史/回放/等待卡/报告所依赖的语义定义与绑定权限（/api/internal/semantic/verify-access）。 */
export async function opVerifyAccess(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    pinnedReleaseIds?: readonly string[];
    refs: readonly {
      kind: "semantic_definition" | "semantic_binding";
      assetId: string;
      versionId?: string;
      bindingId?: string;
    }[];
  },
) {
  const { assets } = await projectVisiblePublishedAssets(client, actor, {
    pinnedReleaseIds: input.pinnedReleaseIds,
  });
  const byAsset = new Map(assets.map((a) => [a.assetId, a]));

  const results = [];
  for (const ref of input.refs) {
    const visible = byAsset.get(ref.assetId);
    if (!visible || (ref.versionId && visible.versionId !== ref.versionId)) {
      results.push({ ...ref, allowed: false, reason: "definition_revoked_or_hidden" });
      continue;
    }
    if (ref.kind === "semantic_binding") {
      if (!actor.permissions.has("semantics.query")) {
        results.push({ ...ref, allowed: false, reason: "query_permission_revoked" });
        continue;
      }
      if (!ref.bindingId) {
        results.push({ ...ref, allowed: false, reason: "missing_binding_id" });
        continue;
      }
      try {
        await getWorkspaceBinding(client, actor, ref.bindingId, true);
        results.push({ ...ref, allowed: true });
      } catch {
        results.push({ ...ref, allowed: false, reason: "binding_revoked" });
      }
      continue;
    }
    results.push({ ...ref, allowed: true });
  }
  return {
    allAllowed: results.every((r) => r.allowed),
    results,
  };
}

/** 9. Chat 主动建议保存前去重校验（/api/internal/semantic/draft-check）。 */
export async function opDraftCheck(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { name: string; code?: string; formula?: string; aliases?: readonly string[] },
) {
  const { assets } = await projectVisiblePublishedAssets(client, actor, { kinds: ["metric"] });
  const targetNorms = new Set(
    [input.name, ...(input.aliases || [])].map((t) => normalizeAlias(t)).filter(Boolean),
  );
  const formulaNorm = input.formula ? normalizeAlias(input.formula) : "";
  const equivalents = assets.filter((a) => {
    if (input.code && a.code === input.code) return true;
    if (targetNorms.has(normalizeAlias(a.name))) return true;
    if (a.aliases.some((al) => targetNorms.has(al.normalized))) return true;
    if (
      formulaNorm &&
      typeof a.definition.formula === "string" &&
      normalizeAlias(a.definition.formula) === formulaNorm
    ) {
      return true;
    }
    return false;
  });
  return {
    hasEquivalent: equivalents.length > 0,
    canDraft:
      actor.permissions.has("semantics.draft") ||
      actor.permissions.has("semantics.manage") ||
      actor.tenantRole === "admin",
    equivalents: equivalents.slice(0, 5).map((e) => toSummaryDto(e)),
  };
}

/** 10. Chat 确认后写入个人或获准范围的指标草稿（/api/internal/semantic/result-draft）。 */
export async function opResultDraft(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    requestKey: string;
    code: string;
    domain: string;
    name: string;
    summary: string;
    unit: string;
    ownerScopeId?: string | null;
    usageScopeId?: string | null;
    definition: Record<string, unknown>;
    aliases?: readonly { text: string; kind?: string }[];
    sourceLocation?: string;
  },
) {
  const ownerScopeId =
    input.ownerScopeId ||
    (await ensureScope(client, {
      kind: "personal",
      tenantId: actor.tenantId,
      ownerUserId: actor.userId,
      displayName: "个人维护",
    }));
  return createOrUpdateDraft(client, actor, {
    requestKey: input.requestKey,
    kind: "metric",
    code: input.code,
    domain: input.domain,
    ownerScopeId,
    usageScopeId: input.usageScopeId || ownerScopeId,
    sourceLocation: input.sourceLocation || "chat:open_query",
    name: input.name,
    summary: input.summary,
    unit: input.unit,
    responsibleRef: "本人（Chat 沉淀草稿）",
    definition: input.definition,
    aliases: input.aliases,
  });
}

/** 11. Chat 修订原指标查找、预览与保存（revision-lookup / revision-preview / revision-save）。 */
export async function opRevisionLookup(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { query: string },
) {
  const { assets } = await projectVisiblePublishedAssets(client, actor, { kinds: ["metric"] });
  const maintainable = assets
    .filter((a) => a.canMaintain)
    .map((a) => ({ asset: a, match: scoreAssetMatch(a, input.query) }))
    .filter((x) => x.match.score > 0)
    .sort((a, b) => b.match.score - a.match.score)
    .slice(0, 5);
  return {
    items: maintainable.map((x) => ({
      ...toSummaryDto(x.asset, x.match.reason),
      contentHash: x.asset.contentHash,
      definition: x.asset.definition,
    })),
  };
}

/** 读取资产在续编修订时的最新基线（若存在未提交草稿/退回版本则自动叠加其字段与 contentHash）。 */
async function loadLatestRevisionBase(client: SqlClient, current: VisibleAssetRecord) {
  if (!current.openDraftId) {
    return {
      versionId: current.versionId,
      versionNo: current.versionNo,
      name: current.name,
      summary: current.summary,
      unit: current.unit,
      definition: current.definition,
      contentHash: current.contentHash,
    };
  }
  const latest = (
    await client.query<{
      version_id: string;
      version_no: number;
      status: string;
      name: string;
      summary: string;
      unit: string;
      definition: Record<string, unknown>;
      content_hash: string;
    }>(
      `SELECT version_id, version_no, status, name, summary, unit, definition, content_hash
       FROM web.semantic_versions
       WHERE asset_id = $1
       ORDER BY version_no DESC
       LIMIT 1`,
      [current.assetId],
    )
  ).rows[0];
  if (latest && (latest.status === "draft" || latest.status === "returned")) {
    return {
      versionId: latest.version_id,
      versionNo: latest.version_no,
      name: latest.name,
      summary: latest.summary,
      unit: latest.unit,
      definition: latest.definition || {},
      contentHash: latest.content_hash,
    };
  }
  return {
    versionId: current.versionId,
    versionNo: current.versionNo,
    name: current.name,
    summary: current.summary,
    unit: current.unit,
    definition: current.definition,
    contentHash: current.contentHash,
  };
}

export async function opRevisionPreview(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { assetId: string; proposedFields: Record<string, unknown> },
) {
  const { assets } = await projectVisiblePublishedAssets(client, actor, { kinds: ["metric"] });
  const current = assets.find((a) => a.assetId === input.assetId);
  if (!current || !current.canMaintain) {
    throw new ApplicationError("forbidden", "当前身份无权修订该指标或指标不存在。");
  }
  const base = await loadLatestRevisionBase(client, current);
  const diffs: { field: string; before: unknown; after: unknown }[] = [];
  for (const [k, after] of Object.entries(input.proposedFields)) {
    const before =
      k === "name"
        ? base.name
        : k === "summary"
          ? base.summary
          : k === "unit"
            ? base.unit
            : base.definition[k];
    if (canonicalHash(before ?? null) !== canonicalHash(after ?? null)) {
      diffs.push({ field: k, before, after });
    }
  }
  return {
    assetId: current.assetId,
    versionId: base.versionId,
    versionNo: base.versionNo,
    code: current.code,
    name: base.name,
    contentHash: base.contentHash,
    hasChanges: diffs.length > 0,
    diffs,
  };
}

export async function opRevisionSave(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    requestKey: string;
    assetId: string;
    expectedContentHash: string;
    proposedFields: Record<string, unknown>;
  },
) {
  const { assets } = await projectVisiblePublishedAssets(client, actor, { kinds: ["metric"] });
  const current = assets.find((a) => a.assetId === input.assetId);
  if (!current || !current.canMaintain) {
    throw new ApplicationError("forbidden", "当前身份无权修订该指标。");
  }
  const base = await loadLatestRevisionBase(client, current);
  const { name, summary, unit, ...defPatch } = input.proposedFields;
  return createOrUpdateDraft(client, actor, {
    requestKey: input.requestKey,
    assetId: current.assetId,
    expectedContentHash: input.expectedContentHash,
    kind: current.kind,
    code: current.code,
    domain: current.domain,
    ownerScopeId: current.ownerScopeId,
    usageScopeId: current.usageScopeId,
    name: typeof name === "string" ? name : base.name,
    summary: typeof summary === "string" ? summary : base.summary,
    unit: typeof unit === "string" ? unit : base.unit,
    responsibleRef: current.responsibleRef,
    definition: { ...base.definition, ...defPatch },
    aliases: current.aliases.map((a) => ({ text: a.text, kind: a.kind })),
  });
}

/** 12. Chat 治理工具调用的审查与送审转发（review-change / submit-change）。 */
export async function opReviewChange(
  client: SqlClient,
  actor: SemanticActorContext,
  input: { versionId: string },
) {
  return reviewRevision(client, actor, input.versionId);
}

export async function opSubmitChange(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    versionId: string;
    expectedDigest: string;
    note?: string;
    requestKey: string;
    bindingId?: string | null;
  },
) {
  return submitRevision(client, actor, input.versionId, {
    requestKey: input.requestKey,
    expectedContentHash: input.expectedDigest,
    bindingId: input.bindingId ?? null,
    note: input.note,
  });
}
