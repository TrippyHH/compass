"use client";
/**
 * 企业语义治理浏览器端 BFF 客户端（对接 /api/web/v1/semantic/* 与 /api/web/v1/analysis/runs/{id}/semantic-results）。
 *
 * 所有写操作均依赖 DocumentSession 自动附带 CSRF Token 与同源校验，并自动附带 tenantId/workspaceId 范围参数。
 */
import type { DocumentSession } from "@/client/request-scope";
import type { components } from "@/generated/api";

export type SemanticAssetKind = "entity" | "term" | "metric";

export type SemanticCatalogItem = {
  assetId: string;
  versionId: string;
  versionNo: number;
  kind: SemanticAssetKind;
  code: string;
  domain: string;
  lifecycle: "active" | "archived";
  status: string;
  name: string;
  summary: string;
  unit: string | null;
  responsibleRef: string;
  ownerScopeId: string;
  ownerScopeKind: string;
  ownerScopeName: string;
  usageScopeId: string;
  usageScopeKind: string;
  usageScopeName: string;
  contentHash: string;
  createdBy: string;
  editedBy: string;
  openDraftId: string | null;
  updatedAt: string;
  canMaintain: boolean;
  hasPublishedBinding: boolean;
  candidateBindingCount: number;
};

export type SemanticRelationNode = {
  relationId: string;
  role: string;
  assetId: string;
  kind: SemanticAssetKind;
  code: string;
  name: string;
  rules?: Record<string, unknown>;
};

export type SemanticBindingItem = {
  bindingId: string;
  versionId: string;
  mode: "aggregate" | "trusted_sql" | "view";
  connectionId: string | null;
  sourceLocator: string;
  targetHash: string;
  status: string;
  trialReceipt: Record<string, unknown> | null;
  accessRequirements: Record<string, unknown>;
  updatedAt: string;
};

export type SemanticAssetDetail = {
  assetId: string;
  kind: SemanticAssetKind;
  code: string;
  domain: string;
  lifecycle: "active" | "archived";
  openDraftId: string | null;
  createdBy: string;
  createdAt: string;
  updatedAt: string;
  ownerScopeId: string;
  ownerScopeKind: string;
  ownerScopeName: string;
  canMaintain: boolean;
  currentVersion: {
    versionId: string;
    versionNo: number;
    name: string;
    summary: string;
    unit: string | null;
    responsibleRef: string;
    usageScopeId: string;
    usageScopeKind: string;
    usageScopeName: string;
    sourceId: string | null;
    sourceLocation: string;
    definition: Record<string, unknown>;
    contentHash: string;
    validationSummary: Record<string, unknown>;
    status: string;
    editedBy: string;
    createdAt: string;
  };
  aliases: Array<{ text: string; normalized: string; kind: string; language: string }>;
  relations: {
    outbound: SemanticRelationNode[];
    inbound: SemanticRelationNode[];
  };
  bindings: SemanticBindingItem[];
  versions: Array<{
    versionId: string;
    versionNo: number;
    name: string;
    status: string;
    contentHash: string;
    editedBy: string;
    createdAt: string;
  }>;
};

export type SemanticScopeItem = {
  scopeId: string;
  kind: string;
  departmentKey: string | null;
  displayName: string;
  canMaintain: boolean;
};

export type SemanticScopesResponse = {
  scopes: SemanticScopeItem[];
  memberships: Array<{ scopeId: string; userId: string; displayName: string; loginName: string }>;
  grants: Array<{ grantId: string; scopeId: string; userId: string; duty: string }>;
};

export type SemanticAssetGrantsView = {
  departments: Array<{ scopeId: string; departmentKey: string; displayName: string }>;
  members: Array<{ userId: string; loginName: string; displayName: string; roleKey: string }>;
  assets: Array<{
    assetId: string;
    kind: "entity" | "metric";
    code: string;
    domain: string;
    name: string;
    usageScopeKind: string;
    usageScopeName: string;
  }>;
  grants: Array<{
    grantId: string;
    assetId: string;
    targetKind: "department" | "member";
    targetId: string;
    active: boolean;
    updatedAt: string;
  }>;
};

export type SemanticSourceItem = {
  sourceId: string;
  ownerScopeId: string;
  sourceKind: string;
  locator: string;
  sourceVersion: string;
  connectionId: string | null;
  title: string;
  excerpt: Record<string, unknown>;
  responsibleRef: string;
  createdAt: string;
};

export type SemanticReleasesView = {
  partitions: Array<{
    partitionScopeId: string;
    kind: string;
    displayName: string;
    stableReleaseId: string | null;
    canaryReleaseId: string | null;
    canaryAudience: Record<string, unknown>;
    generation: number;
  }>;
  releases: Array<{
    releaseId: string;
    partitionScopeId: string;
    generation: number;
    channel: string;
    manifestHash: string;
    audience: Record<string, unknown>;
    note: string;
    publishedBy: string;
    publishedAt: string;
    revoked: boolean;
  }>;
};

export type SemanticReviewView = {
  versionId: string;
  assetId: string;
  versionNo: number;
  code: string;
  name: string;
  status: string;
  contentHash: string;
  canSubmit: boolean;
  findings: Array<{ severity: string; code: string; message: string }>;
  impact: {
    dependentAssets: Array<{ asset_id: string; code: string; name: string; relation_role: string }>;
    registeredReferences: Array<{ ref_kind: string; ref_id: string; ref_title: string }>;
    coverageNotice: string;
  };
  reviews: Array<{
    step: string;
    decision: string;
    actor_user_id: string;
    comment: string;
    created_at: string;
    approval_digest: string;
  }>;
};

export type SemanticResultSuggestion = components["schemas"]["SemanticResultSuggestion"];
export type SemanticResultsListResponse = components["schemas"]["SemanticResultsListResponse"];
export type SemanticResultActionResponse = components["schemas"]["SemanticResultActionResponse"];

export type SemanticScopeParams = { tenantId: string; workspaceId: string };

function qs(
  scope: SemanticScopeParams,
  extra: Record<string, string | number | undefined | null> = {},
): string {
  const sp = new URLSearchParams({ tenantId: scope.tenantId, workspaceId: scope.workspaceId });
  for (const [k, v] of Object.entries(extra)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  return `?${sp.toString()}`;
}

/** 创建面向当前租户/工作区语义治理接口的类型安全客户端。 */
export function createSemanticClient(api: DocumentSession, scope: SemanticScopeParams) {
  return {
    listAssets(
      filters: {
        kind?: string;
        domain?: string;
        ownerScopeId?: string;
        status?: string;
        q?: string;
      } = {},
    ) {
      return api.request<{ items: SemanticCatalogItem[]; total: number }>(
        `semantic/assets${qs(scope, filters)}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    getAsset(assetId: string) {
      return api.request<SemanticAssetDetail>(
        `semantic/assets/${encodeURIComponent(assetId)}${qs(scope)}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    saveAndPublishAsset(payload: {
      assetId?: string;
      expectedContentHash?: string;
      kind: SemanticAssetKind;
      code: string;
      domain: string;
      ownerScopeId?: string;
      usageScopeId?: string;
      name: string;
      summary: string;
      unit?: string;
      responsibleRef?: string;
      definition: Record<string, unknown>;
      aliases?: Array<{ text: string; kind?: string; language?: string }>;
      relations?: Array<{ targetAssetId: string; role: string; rules?: Record<string, unknown> }>;
      note?: string;
      requestKey?: string;
    }) {
      return api.request<{ assetId: string; versionId: string; versionNo: number }>(
        `semantic/assets${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), ...payload },
        { retainOnNotFound: true, timeoutMs: 25_000 },
      );
    },
    archiveAsset(assetId: string, expectedContentHash: string, reason?: string) {
      return api.request<{ archived: boolean; assetId: string }>(
        `semantic/assets/${encodeURIComponent(assetId)}/remove${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), expectedContentHash, reason },
        { retainOnNotFound: true },
      );
    },
    listScopes() {
      return api.request<SemanticScopesResponse>(
        `semantic/scopes${qs(scope)}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    listSources() {
      return api.request<{ items: SemanticSourceItem[] }>(
        `semantic/sources${qs(scope)}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    registerSource(payload: {
      ownerScopeId?: string;
      sourceKind: "schema" | "sql" | "bi" | "report" | "document" | "seed_package" | "connection";
      locator: string;
      sourceVersion: string;
      connectionId?: string | null;
      title: string;
      excerpt?: Record<string, unknown>;
      responsibleRef?: string;
    }) {
      return api.request<{ sourceId: string }>(
        `semantic/sources${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), excerpt: {}, ...payload },
        { retainOnNotFound: true },
      );
    },
    getAssetGrants() {
      return api.request<SemanticAssetGrantsView>(
        `semantic/asset-grants${qs(scope)}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    batchUpdateAssetGrants(payload: {
      mode: "department" | "member";
      targetIds: string[];
      assetIds: string[];
      active: boolean;
    }) {
      return api.request<{ updated: number }>(
        `semantic/asset-grants${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), ...payload },
        { retainOnNotFound: true },
      );
    },
    createDraftRevision(payload: {
      assetId?: string;
      kind: SemanticAssetKind;
      code: string;
      domain: string;
      ownerScopeId?: string;
      usageScopeId?: string;
      name: string;
      summary: string;
      unit?: string;
      definition: Record<string, unknown>;
      aliases?: Array<{ text: string; kind?: string; language?: string }>;
      note?: string;
    }) {
      return api.request<{ assetId: string; versionId: string; versionNo: number; contentHash: string }>(
        `semantic/revisions${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), ...payload },
        { retainOnNotFound: true },
      );
    },
    reviewRevision(versionId: string) {
      return api.request<SemanticReviewView>(
        `semantic/revisions/${encodeURIComponent(versionId)}/review${qs(scope)}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    submitRevision(versionId: string, expectedContentHash: string, bindingId?: string | null, note?: string) {
      return api.request<Record<string, unknown>>(
        `semantic/revisions/${encodeURIComponent(versionId)}/submit${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), expectedContentHash, bindingId: bindingId ?? null, note },
        { retainOnNotFound: true },
      );
    },
    approveBusiness(versionId: string, comment?: string) {
      return api.request<Record<string, unknown>>(
        `semantic/revisions/${encodeURIComponent(versionId)}/approve-business${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), comment },
        { retainOnNotFound: true },
      );
    },
    approveData(versionId: string, comment?: string) {
      return api.request<Record<string, unknown>>(
        `semantic/revisions/${encodeURIComponent(versionId)}/approve-data${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), comment },
        { retainOnNotFound: true },
      );
    },
    returnRevision(versionId: string, comment: string) {
      return api.request<Record<string, unknown>>(
        `semantic/revisions/${encodeURIComponent(versionId)}/return${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), comment },
        { retainOnNotFound: true },
      );
    },
    publishRevision(
      versionId: string,
      payload: {
        expectedGeneration: number;
        channel: "stable" | "canary";
        audience?: { userIds?: string[]; scopeIds?: string[]; workspaceIds?: string[] };
        note?: string;
      },
    ) {
      return api.request<Record<string, unknown>>(
        `semantic/revisions/${encodeURIComponent(versionId)}/publish${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), ...payload },
        { retainOnNotFound: true },
      );
    },
    upsertBinding(payload: {
      bindingId?: string;
      versionId: string;
      mode: "aggregate" | "trusted_sql" | "view";
      connectionId: string | null;
      sourceLocator?: string;
      sqlBody?: string;
      paramSchema?: Record<string, unknown>;
      accessRequirements?: Record<string, unknown>;
    }) {
      return api.request<{ bindingId: string; targetHash: string; status: string }>(
        `semantic/bindings${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), ...payload },
        { retainOnNotFound: true },
      );
    },
    trialBinding(
      bindingId: string,
      payload: {
        expectedTargetHash?: string;
        params: Record<string, unknown>;
        expectedValue: string | number;
        tolerance?: number;
      },
    ) {
      return api.request<{
        bindingId: string;
        status: string;
        trialReceipt: {
          passed: boolean;
          actualValue: unknown;
          actualStatus: string;
          rowCount: number;
          dataRelease: string;
        };
      }>(
        `semantic/bindings/${encodeURIComponent(bindingId)}/trial${qs(scope)}`,
        "POST",
        payload,
        { retainOnNotFound: true, timeoutMs: 35_000 },
      );
    },
    listReleases() {
      return api.request<SemanticReleasesView>(
        `semantic/releases${qs(scope)}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    rollbackRelease(payload: {
      partitionScopeId: string;
      targetReleaseId: string;
      expectedGeneration: number;
      reason: string;
    }) {
      return api.request<Record<string, unknown>>(
        `semantic/releases/rollback${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), ...payload },
        { retainOnNotFound: true },
      );
    },
    revokeTarget(payload: {
      partitionScopeId: string;
      targetKind: "release" | "binding" | "asset" | "version";
      targetId: string;
      reason: string;
    }) {
      return api.request<Record<string, unknown>>(
        `semantic/releases/revoke${qs(scope)}`,
        "POST",
        { requestKey: crypto.randomUUID(), ...payload },
        { retainOnNotFound: true },
      );
    },
    listRunSemanticResults(runId: string) {
      return api.request<SemanticResultsListResponse>(
        `analysis/runs/${encodeURIComponent(runId)}/semantic-results${qs(scope)}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    actOnRunSemanticResult(
      runId: string,
      payload: {
        offerId: string;
        action: "save" | "dismiss";
        fields?: Record<string, unknown>;
        requestKey?: string;
      },
    ) {
      return api.request<SemanticResultActionResponse>(
        `analysis/runs/${encodeURIComponent(runId)}/semantic-results`,
        "POST",
        { tenantId: scope.tenantId, workspaceId: scope.workspaceId, ...payload },
        { retainOnNotFound: true },
      );
    },
  };
}

export type SemanticClient = ReturnType<typeof createSemanticClient>;
