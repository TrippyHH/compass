import "server-only";
import { z } from "zod";
import { uuid } from "../contracts/web";
import { withTransaction } from "./platform/db";
import { ApplicationError } from "./platform/errors";
import {
  opBinding,
  opContext,
  opDefinition,
  opDraftCheck,
  opGlossary,
  opManifest,
  opResolve,
  opResultDraft,
  opReviewChange,
  opRevisionLookup,
  opRevisionPreview,
  opRevisionSave,
  opSearch,
  opSubmitChange,
  opVerifyAccess,
  resolveSemanticActor,
} from "./modules/semantic/public";

const WRITE_OPS = new Set(["result-draft", "revision-save", "submit-change"]);

/**
 * 组合根内部分发函数：供 app/api/internal/semantic/[op]/route.ts 经组合边界调用，
 * 避免 Next.js 路由层绕过组合根直接依赖业务模块。
 */
export async function executeInternalSemanticOp(
  op: string,
  context: {
    actor_user_id: string;
    scope: { kind: "tenant"; tenant_id: string; workspace_id: string };
  },
  p: Record<string, unknown>,
): Promise<unknown> {
  const txMode = WRITE_OPS.has(op) ? "command" : "query";
  return withTransaction(txMode, async (client) => {
    const actor = await resolveSemanticActor(
      client,
      context.actor_user_id,
      context.scope.tenant_id,
      context.scope.workspace_id,
    );

    switch (op) {
      case "manifest":
        return opManifest(client, actor);
      case "context":
        return opContext(
          client,
          actor,
          z
            .strictObject({
              question: z.string().max(4000).default(""),
              pinnedReleaseIds: z.array(uuid).optional(),
              maxMatched: z.number().int().min(1).max(8).optional(),
            })
            .parse(p),
        );
      case "glossary":
        return opGlossary(
          client,
          actor,
          z.strictObject({ pinnedReleaseIds: z.array(uuid).optional() }).parse(p),
        );
      case "search":
        return opSearch(
          client,
          actor,
          z
            .strictObject({
              query: z.string().max(400).default(""),
              kinds: z.array(z.enum(["entity", "term", "metric"])).optional(),
              domain: z.string().max(64).optional(),
              scopeFilter: z.string().max(32).optional(),
              offset: z.number().int().min(0).optional(),
              limit: z.number().int().min(1).max(50).optional(),
              pinnedReleaseIds: z.array(uuid).optional(),
            })
            .parse(p),
        );
      case "definition":
        return opDefinition(
          client,
          actor,
          z
            .strictObject({
              assetId: uuid,
              versionId: uuid.optional(),
              pinnedReleaseIds: z.array(uuid).optional(),
            })
            .parse(p),
        );
      case "resolve":
        return opResolve(
          client,
          actor,
          z
            .strictObject({
              mention: z.string().trim().min(1).max(400),
              metricId: uuid.nullable().optional(),
              dimensions: z.array(z.string().max(64)).optional(),
              parameters: z
                .strictObject({
                  start: z.string().max(32).optional(),
                  end: z.string().max(32).optional(),
                  group_by: z.string().max(64).optional(),
                  filters: z.record(z.string(), z.unknown()).optional(),
                })
                .optional(),
              historicalAsOf: z.string().max(64).nullable().optional(),
              pinnedReleaseIds: z.array(uuid).optional(),
            })
            .parse(p),
        );
      case "binding":
        return opBinding(
          client,
          actor,
          z
            .strictObject({
              assetId: uuid,
              versionId: uuid,
              bindingId: uuid,
              pinnedReleaseIds: z.array(uuid).optional(),
            })
            .parse(p),
        );
      case "verify-access":
        return opVerifyAccess(
          client,
          actor,
          z
            .strictObject({
              pinnedReleaseIds: z.array(uuid).optional(),
              refs: z
                .array(
                  z.strictObject({
                    kind: z.enum(["semantic_definition", "semantic_binding"]),
                    assetId: uuid,
                    versionId: uuid.optional(),
                    bindingId: uuid.optional(),
                  }),
                )
                .max(200),
            })
            .parse(p),
        );
      case "draft-check":
        return opDraftCheck(
          client,
          actor,
          z
            .strictObject({
              name: z.string().trim().min(1).max(160),
              code: z.string().max(120).optional(),
              formula: z.string().max(1000).optional(),
              aliases: z.array(z.string().max(160)).optional(),
            })
            .parse(p),
        );
      case "result-draft":
        return opResultDraft(
          client,
          actor,
          z
            .strictObject({
              requestKey: z.string().trim().min(1).max(128),
              code: z.string().trim().min(2).max(120),
              domain: z.string().trim().min(1).max(64),
              name: z.string().trim().min(1).max(160),
              summary: z.string().max(2000).default(""),
              unit: z.string().trim().min(1).max(64),
              ownerScopeId: uuid.nullable().optional(),
              usageScopeId: uuid.nullable().optional(),
              definition: z.record(z.string(), z.unknown()),
              aliases: z
                .array(
                  z.strictObject({
                    text: z.string().trim().min(1).max(160),
                    kind: z.string().optional(),
                  }),
                )
                .optional(),
              sourceLocation: z.string().max(300).optional(),
            })
            .parse(p),
        );
      case "revision-lookup":
        return opRevisionLookup(
          client,
          actor,
          z.strictObject({ query: z.string().trim().min(1).max(200) }).parse(p),
        );
      case "revision-preview":
        return opRevisionPreview(
          client,
          actor,
          z
            .strictObject({
              assetId: uuid,
              proposedFields: z.record(z.string(), z.unknown()),
            })
            .parse(p),
        );
      case "revision-save":
        return opRevisionSave(
          client,
          actor,
          z
            .strictObject({
              requestKey: z.string().trim().min(1).max(128),
              assetId: uuid,
              expectedContentHash: z.string().regex(/^[0-9a-f]{64}$/),
              proposedFields: z.record(z.string(), z.unknown()),
            })
            .parse(p),
        );
      case "review-change":
        return opReviewChange(client, actor, z.strictObject({ versionId: uuid }).parse(p));
      case "submit-change":
        return opSubmitChange(
          client,
          actor,
          z
            .strictObject({
              versionId: uuid,
              expectedDigest: z.string().regex(/^[0-9a-f]{64}$/),
              note: z.string().max(1000).optional(),
              requestKey: z.string().trim().min(1).max(128),
              bindingId: uuid.nullable().optional(),
            })
            .parse(p),
        );
      default:
        throw new ApplicationError("not_found", `未知内部语义操作：${op}`);
    }
  });
}
