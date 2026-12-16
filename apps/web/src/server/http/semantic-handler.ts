import "server-only";
import { randomUUID } from "node:crypto";
import { z } from "zod";
import { uuid } from "../../contracts/web";
import { snapshotViewRevision } from "../composition";
import { withTransaction } from "../platform/db";
import { ApplicationError, reject } from "../platform/errors";
import { bindIdentity } from "../modules/identity/infrastructure/pg-identity";
import {
  archiveAsset,
  approveBusinessRevision,
  approveDataRevision,
  batchUpdateAssetGrants,
  createOrUpdateDraft,
  getAssetDetail,
  getAssetGrantsView,
  getWorkspaceBinding,
  listCatalogAssets,
  listPartitionReleases,
  listScopesAndGrants,
  listSources,
  publishApprovedRevision,
  recordBindingTrial,
  registerSource,
  resolveSemanticActor,
  returnRevision,
  reviewRevision,
  revokeSemanticTarget,
  rollbackPartitionRelease,
  saveAndPublishAsset,
  setScopeGrant,
  setScopeMembership,
  submitRevision,
  upsertDepartmentScope,
  upsertExecutionBinding,
} from "../modules/semantic/public";
import { errorResponse, jsonResponse, readJson } from "./responses";
import { requireCsrf, requireSameOrigin } from "./security";

const scopeQuery = z.strictObject({
  tenantId: uuid,
  workspaceId: uuid,
  kind: z.enum(["entity", "term", "metric"]).optional(),
  domain: z.string().trim().max(64).optional(),
  ownerScopeId: uuid.optional(),
  status: z.string().trim().max(32).optional(),
  q: z.string().trim().max(120).optional(),
});

const basicScopeQuery = z.strictObject({
  tenantId: uuid,
  workspaceId: uuid,
});

const aliasInput = z.strictObject({
  text: z.string().trim().min(1).max(160),
  kind: z.enum(["preferred", "synonym", "abbreviation", "confusable"]).optional(),
  language: z.string().trim().min(1).max(24).optional(),
});

const relationInput = z.strictObject({
  targetAssetId: uuid,
  role: z.enum(["denotes", "entity_join", "derived_from", "depends_on", "bound_by"]),
  rules: z.record(z.string(), z.unknown()).optional(),
});

const assetWriteInput = z.strictObject({
  requestKey: z.string().trim().min(1).max(128).optional(),
  assetId: uuid.optional(),
  expectedContentHash: z.string().regex(/^[0-9a-f]{64}$/).optional(),
  kind: z.enum(["entity", "term", "metric"]),
  code: z.string().trim().min(2).max(120),
  domain: z.string().trim().min(1).max(64),
  ownerScopeId: uuid.optional(),
  usageScopeId: uuid.optional(),
  sourceId: uuid.nullable().optional(),
  sourceLocation: z.string().max(300).optional(),
  name: z.string().trim().min(1).max(160),
  summary: z.string().max(2000).default(""),
  unit: z.string().max(64).optional(),
  responsibleRef: z.string().max(120).optional(),
  definition: z.record(z.string(), z.unknown()),
  aliases: z.array(aliasInput).max(30).optional(),
  relations: z.array(relationInput).max(50).optional(),
  note: z.string().max(500).optional(),
});

/** 调用 Agent 内部试算接口 /v1/semantic/trial，在真实受管只读连接上校验绑定 SQL。 */
async function callAgentBindingTrial(
  actorUserId: string,
  tenantId: string,
  workspaceId: string,
  payload: {
    bindingId: string;
    connectionId: string;
    sqlBody: string;
    targetHash: string;
    paramSchema: Record<string, unknown>;
    accessRequirements: Record<string, unknown>;
    params: Record<string, unknown>;
  },
): Promise<{ actualValue: string | number | null; actualStatus: string; rowCount: number; dataRelease: string }> {
  const agentUrl = (process.env.AGENT_API_URL || "http://127.0.0.1:8102").replace(/\/$/, "");
  const token = process.env.COMPASS_AGENT_SERVICE_TOKEN || "";
  if (!agentUrl || !token) {
    throw new ApplicationError("unavailable", "Agent 试算服务未配置。");
  }
  const ctxHeader = Buffer.from(
    JSON.stringify({
      actor_user_id: actorUserId,
      scope: { kind: "tenant", tenant_id: tenantId, workspace_id: workspaceId },
      purpose: "chat",
    }),
    "utf8",
  ).toString("base64url");

  const res = await fetch(`${agentUrl}/v1/semantic/trial`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "X-Compass-Context": ctxHeader,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(30_000),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { error?: { message?: string } } | null;
    throw new ApplicationError(
      res.status === 403 ? "forbidden" : res.status === 422 ? "validation_failed" : "unavailable",
      body?.error?.message || "Agent 绑定试算执行失败。",
    );
  }
  return (await res.json()) as {
    actualValue: string | number | null;
    actualStatus: string;
    rowCount: number;
    dataRelease: string;
  };
}

/** 判断请求路由是否归属第 22 课语义治理 BFF 路由前缀 /api/web/v1/semantic/... */
export function isSemanticRoute(route: string): boolean {
  return route === "semantic" || route.startsWith("semantic/");
}

function extractQuery(url: URL): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of url.searchParams) {
    if (Object.hasOwn(out, k)) reject("validation_failed");
    out[k] = v;
  }
  return out;
}

/** 处理全部公开 Web 语义治理管理台 BFF 请求（会话鉴权 + 同源/CSRF 校验 + no-store）。 */
export async function handleSemanticRequest(
  request: Request,
  token?: string,
): Promise<Response> {
  try {
    const url = new URL(request.url);
    const subPath = url.pathname.slice("/api/web/v1/semantic/".length).split("/").filter(Boolean);
    const method = request.method;
    const writing = method !== "GET";
    if (writing) requireSameOrigin(request);
    if (!token) reject("unauthenticated");
    const sessionToken: string = token;
    if (writing) requireCsrf(request, sessionToken);

    const queryRaw = extractQuery(url);

    // 1. 绑定试算特殊路径：需要读取绑定 -> 外部调用 Agent 试算 -> 落库回执（避免长事务持锁）
    if (
      subPath.length === 3 &&
      subPath[0] === "bindings" &&
      subPath[2] === "trial" &&
      method === "POST"
    ) {
      const { tenantId, workspaceId } = basicScopeQuery.parse(queryRaw);
      const bindingId = uuid.parse(subPath[1]);
      const body = z
        .strictObject({
          expectedTargetHash: z.string().regex(/^[0-9a-f]{64}$/).optional(),
          params: z.record(z.string(), z.unknown()),
          expectedValue: z.union([z.string(), z.number()]),
          tolerance: z.number().nonnegative().optional(),
        })
        .parse(await readJson(request, 65_536));

      const prepared = await withTransaction("query", async (client) => {
        const identity = await bindIdentity(client).requireActor(sessionToken);
        const actor = await resolveSemanticActor(client, identity.userId, tenantId, workspaceId);
        // 调用 Agent 试算前先强制校验管理/审批权限，阻断无权成员借接口探针跑 SQL
        if (
          actor.tenantRole !== "admin" &&
          !actor.permissions.has("semantics.manage") &&
          !actor.permissions.has("semantics.approve")
        ) {
          throw new ApplicationError("forbidden", "当前身份无权执行绑定试算校验。");
        }
        const binding = await getWorkspaceBinding(client, actor, bindingId, false);
        return { actor, binding };
      });

      if (!prepared.binding.connection_id) {
        throw new ApplicationError("validation_failed", "执行绑定尚未选择受管只读数据连接。");
      }
      // 公开 BFF 严禁接收客户端伪造的 actualStatus/actualValue，所有试算结果必须来自服务端受管只读执行
      const trialOutcome = await callAgentBindingTrial(
        prepared.actor.userId,
        tenantId,
        workspaceId,
        {
          bindingId,
          connectionId: prepared.binding.connection_id,
          sqlBody: prepared.binding.sql_body,
          targetHash: prepared.binding.target_hash,
          paramSchema: prepared.binding.param_schema,
          accessRequirements: prepared.binding.access_requirements,
          params: body.params,
        },
      );

      const saved = await withTransaction("command", async (client) => {
        const identity = await bindIdentity(client).requireActor(sessionToken);
        const actor = await resolveSemanticActor(client, identity.userId, tenantId, workspaceId);
        const value = await recordBindingTrial(client, actor, bindingId, {
          expectedTargetHash: body.expectedTargetHash,
          params: body.params,
          expectedValue: body.expectedValue,
          tolerance: body.tolerance,
          ...trialOutcome,
        });
        const viewRevision = await snapshotViewRevision(client, identity);
        return { value, viewRevision };
      });
      return jsonResponse(saved.value, saved.viewRevision, 200);
    }

    // 2. 其余读写均在单一事务内先鉴权后解析并执行，并同步计算 X-Compass-View-Revision
    const mode = writing ? "command" : "query";
    const result = await withTransaction(mode, async (client) => {
      const identity = await bindIdentity(client).requireActor(sessionToken);
      const { tenantId, workspaceId } = basicScopeQuery.parse({
        tenantId: queryRaw.tenantId,
        workspaceId: queryRaw.workspaceId,
      });
      const actor = await resolveSemanticActor(client, identity.userId, tenantId, workspaceId);
      const body = writing ? await readJson(request, 262_144) : undefined;
      const value = await (async () => {

      // GET / POST /api/web/v1/semantic/assets
      if (subPath.length === 1 && subPath[0] === "assets") {
        if (method === "GET") {
          const parsed = scopeQuery.parse(queryRaw);
          return listCatalogAssets(client, actor, {
            kind: parsed.kind,
            domain: parsed.domain,
            ownerScopeId: parsed.ownerScopeId,
            status: parsed.status,
            q: parsed.q,
          });
        }
        if (method === "POST") {
          const parsed = assetWriteInput.parse(body);
          return saveAndPublishAsset(client, actor, {
            ...parsed,
            requestKey: parsed.requestKey || randomUUID(),
          });
        }
      }

      // GET /api/web/v1/semantic/assets/{id}
      if (subPath.length === 2 && subPath[0] === "assets" && method === "GET") {
        return getAssetDetail(client, actor, uuid.parse(subPath[1]));
      }

      // POST /api/web/v1/semantic/assets/{id}/remove
      if (
        subPath.length === 3 &&
        subPath[0] === "assets" &&
        subPath[2] === "remove" &&
        method === "POST"
      ) {
        const assetId = uuid.parse(subPath[1]);
        const parsed = z
          .strictObject({
            requestKey: z.string().trim().min(1).max(128).optional(),
            expectedContentHash: z.string().regex(/^[0-9a-f]{64}$/),
            reason: z.string().max(500).optional(),
          })
          .parse(body);
        return archiveAsset(client, actor, assetId, {
          ...parsed,
          requestKey: parsed.requestKey || randomUUID(),
        });
      }

      // GET / POST /api/web/v1/semantic/sources
      if (subPath.length === 1 && subPath[0] === "sources") {
        if (method === "GET") return listSources(client, actor);
        if (method === "POST") {
          const parsed = z
            .strictObject({
              requestKey: z.string().trim().min(1).max(128).optional(),
              ownerScopeId: uuid.optional(),
              sourceKind: z.enum(["schema", "sql", "bi", "report", "document", "seed_package", "connection"]),
              locator: z.string().trim().min(1).max(300),
              sourceVersion: z.string().trim().min(1).max(80),
              connectionId: uuid.nullable().optional(),
              title: z.string().trim().min(1).max(200),
              excerpt: z.record(z.string(), z.unknown()).default({}),
              responsibleRef: z.string().max(120).optional(),
            })
            .parse(body);
          return registerSource(client, actor, {
            ...parsed,
            requestKey: parsed.requestKey || randomUUID(),
          });
        }
      }

      // GET / POST /api/web/v1/semantic/asset-grants
      if (subPath.length === 1 && subPath[0] === "asset-grants") {
        if (method === "GET") return getAssetGrantsView(client, actor);
        if (method === "POST") {
          const parsed = z
            .strictObject({
              mode: z.enum(["department", "member"]),
              targetIds: z.array(uuid).min(1).max(100),
              assetIds: z.array(uuid).min(1).max(100),
              active: z.boolean(),
              requestKey: z.string().trim().min(1).max(128).optional(),
            })
            .parse(body);
          return batchUpdateAssetGrants(client, actor, {
            ...parsed,
            requestKey: parsed.requestKey || randomUUID(),
          });
        }
      }

      // GET / POST /api/web/v1/semantic/scopes & grants & memberships
      if (subPath.length === 1 && subPath[0] === "scopes") {
        if (method === "GET") return listScopesAndGrants(client, actor);
        if (method === "POST") {
          const parsed = z
            .strictObject({
              kind: z.enum(["department", "role"]),
              departmentKey: z.string().regex(/^[a-z0-9][a-z0-9._-]{1,63}$/),
              displayName: z.string().trim().min(1).max(120),
            })
            .parse(body);
          return upsertDepartmentScope(client, actor, parsed);
        }
      }
      if (subPath.length === 1 && subPath[0] === "memberships" && method === "POST") {
        const parsed = z
          .strictObject({ scopeId: uuid, userId: uuid, active: z.boolean() })
          .parse(body);
        return setScopeMembership(client, actor, parsed);
      }
      if (subPath.length === 1 && subPath[0] === "grants" && method === "POST") {
        const parsed = z
          .strictObject({
            scopeId: uuid,
            userId: uuid,
            duty: z.enum(["maintain", "share", "approve_business", "approve_data", "publish"]),
            active: z.boolean(),
          })
          .parse(body);
        return setScopeGrant(client, actor, parsed);
      }

      // POST /api/web/v1/semantic/bindings
      if (subPath.length === 1 && subPath[0] === "bindings" && method === "POST") {
        const parsed = z
          .strictObject({
            requestKey: z.string().trim().min(1).max(128).optional(),
            bindingId: uuid.optional(),
            versionId: uuid,
            mode: z.enum(["aggregate", "trusted_sql", "view"]),
            connectionId: uuid.nullable().default(null),
            sourceLocator: z.string().max(200).optional(),
            sqlBody: z.string().max(65_536).optional(),
            compileSpec: z.record(z.string(), z.unknown()).optional(),
            paramSchema: z.record(z.string(), z.unknown()).optional(),
            resultSchema: z.record(z.string(), z.unknown()).optional(),
            accessRequirements: z.record(z.string(), z.unknown()).optional(),
          })
          .parse(body);
        return upsertExecutionBinding(client, actor, {
          ...parsed,
          compileSpec: parsed.compileSpec as Parameters<typeof upsertExecutionBinding>[2]["compileSpec"],
          requestKey: parsed.requestKey || randomUUID(),
        });
      }

      // POST /api/web/v1/semantic/revisions (新建/续编草稿)
      if (subPath.length === 1 && subPath[0] === "revisions" && method === "POST") {
        const parsed = assetWriteInput.parse(body);
        return createOrUpdateDraft(client, actor, {
          ...parsed,
          requestKey: parsed.requestKey || randomUUID(),
        });
      }

      // GET /api/web/v1/semantic/revisions/{id}/review
      if (
        subPath.length === 3 &&
        subPath[0] === "revisions" &&
        subPath[2] === "review" &&
        method === "GET"
      ) {
        return reviewRevision(client, actor, uuid.parse(subPath[1]));
      }

      // POST /api/web/v1/semantic/revisions/{id}/{action}
      if (subPath.length === 3 && subPath[0] === "revisions" && method === "POST") {
        const versionId = uuid.parse(subPath[1]);
        const action = subPath[2];
        if (action === "submit") {
          const parsed = z
            .strictObject({
              requestKey: z.string().trim().min(1).max(128).optional(),
              expectedContentHash: z.string().regex(/^[0-9a-f]{64}$/),
              bindingId: uuid.nullable().optional(),
              note: z.string().max(1000).optional(),
            })
            .parse(body);
          return submitRevision(client, actor, versionId, {
            ...parsed,
            requestKey: parsed.requestKey || randomUUID(),
          });
        }
        if (action === "approve-business") {
          const parsed = z
            .strictObject({
              requestKey: z.string().trim().min(1).max(128).optional(),
              comment: z.string().max(2000).optional(),
            })
            .parse(body);
          return approveBusinessRevision(client, actor, versionId, {
            ...parsed,
            requestKey: parsed.requestKey || randomUUID(),
          });
        }
        if (action === "approve-data") {
          const parsed = z
            .strictObject({
              requestKey: z.string().trim().min(1).max(128).optional(),
              comment: z.string().max(2000).optional(),
            })
            .parse(body);
          return approveDataRevision(client, actor, versionId, {
            ...parsed,
            requestKey: parsed.requestKey || randomUUID(),
          });
        }
        if (action === "return") {
          const parsed = z
            .strictObject({
              requestKey: z.string().trim().min(1).max(128).optional(),
              comment: z.string().trim().min(1).max(2000),
            })
            .parse(body);
          return returnRevision(client, actor, versionId, {
            ...parsed,
            requestKey: parsed.requestKey || randomUUID(),
          });
        }
        if (action === "publish") {
          const parsed = z
            .strictObject({
              requestKey: z.string().trim().min(1).max(128).optional(),
              expectedGeneration: z.number().int().nonnegative(),
              channel: z.enum(["stable", "canary"]).default("stable"),
              audience: z
                .strictObject({
                  userIds: z.array(uuid).optional(),
                  scopeIds: z.array(uuid).optional(),
                  workspaceIds: z.array(uuid).optional(),
                })
                .optional(),
              note: z.string().max(1000).optional(),
            })
            .parse(body);
          return publishApprovedRevision(client, actor, versionId, {
            ...parsed,
            requestKey: parsed.requestKey || randomUUID(),
          });
        }
      }

      // GET /api/web/v1/semantic/releases, POST rollback / revoke
      if (subPath.length === 1 && subPath[0] === "releases" && method === "GET") {
        return listPartitionReleases(client, actor);
      }
      if (subPath.length === 2 && subPath[0] === "releases" && subPath[1] === "rollback" && method === "POST") {
        const parsed = z
          .strictObject({
            requestKey: z.string().trim().min(1).max(128).optional(),
            partitionScopeId: uuid,
            targetReleaseId: uuid,
            expectedGeneration: z.number().int().nonnegative(),
            clearCanary: z.boolean().optional(),
            reason: z.string().trim().min(1).max(1000),
          })
          .parse(body);
        return rollbackPartitionRelease(client, actor, {
          ...parsed,
          requestKey: parsed.requestKey || randomUUID(),
        });
      }
      if (subPath.length === 2 && subPath[0] === "releases" && subPath[1] === "revoke" && method === "POST") {
        const parsed = z
          .strictObject({
            requestKey: z.string().trim().min(1).max(128).optional(),
            partitionScopeId: uuid,
            targetKind: z.enum(["release", "binding", "asset", "version"]),
            targetId: uuid,
            reason: z.string().trim().min(1).max(1000),
          })
          .parse(body);
        return revokeSemanticTarget(client, actor, {
          ...parsed,
          requestKey: parsed.requestKey || randomUUID(),
        });
      }

      reject("not_found");
      })();
      const viewRevision = await snapshotViewRevision(client, identity);
      return { value, viewRevision };
    });

    return jsonResponse(result.value, result.viewRevision, 200);
  } catch (error) {
    return errorResponse(error);
  }
}
