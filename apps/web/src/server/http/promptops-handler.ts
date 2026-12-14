import "server-only";
import { z } from "zod";
import { isModelContract } from "../../contracts/model-contract";
import { traceHeaders } from "../../contracts/trace-context";
import { uuid } from "../../contracts/web";
import { execute } from "../composition";
import { ApplicationError, MODEL_ERRORS, reject } from "../platform/errors";
import { errorResponse, privateHeaders, readJson } from "./responses";
import { requireCsrf, requireSameOrigin } from "./security";

/**
 * PromptOps 管理端与公开启动卡片 BFF 代理处理器。
 *
 * 路由优先级约束：
 * - 在 handler.ts 中必须先于 analysis / models 通配路由匹配；
 * - 公开启动卡片只按已授权 purpose（chat / test）代理至 Agent `/v1/prompt-starters`，
 *   不透传任意路径或草稿参数；
 * - `/platform/promptops/*` 全部要求平台管理员权限（promptops_manage），
 *   POST 强制同源与 CSRF，保留 403/404/409/413/422/503 领域错误与 detail 字段。
 */

const PROMPTOPS_BODY_LIMIT = 1024 * 1024;
const PROMPTOPS_RESPONSE_LIMIT = 2 * 1024 * 1024;
const scopeQuery = z.strictObject({ tenantId: uuid, workspaceId: uuid });

type PromptOpsEndpoint = {
  method: "GET" | "POST";
  agentPath: string;
  requestSchema?: string;
  responseSchema: string;
  allowedQuery?: readonly string[];
};

const PROMPTOPS_ENDPOINTS: Record<string, PromptOpsEndpoint> = {
  tree: {
    method: "GET",
    agentPath: "/v1/promptops/tree",
    responseSchema: "PromptTree",
    allowedQuery: ["prefix", "q", "cursor", "limit"],
  },
  file: {
    method: "GET",
    agentPath: "/v1/promptops/file",
    responseSchema: "PromptFileDetail",
    allowedQuery: ["path", "version"],
  },
  history: {
    method: "GET",
    agentPath: "/v1/promptops/history",
    responseSchema: "PromptHistory",
    allowedQuery: ["path", "cursor", "limit"],
  },
  snapshots: {
    method: "GET",
    agentPath: "/v1/promptops/snapshots",
    responseSchema: "PromptSnapshots",
    allowedQuery: ["cursor", "limit"],
  },
  snapshot: {
    method: "GET",
    agentPath: "/v1/promptops/snapshot",
    responseSchema: "PromptSnapshot",
    allowedQuery: ["snapshot_no", "cursor", "limit"],
  },
  commands: {
    method: "GET",
    agentPath: "/v1/promptops/commands",
    responseSchema: "PromptReceipt",
    allowedQuery: ["request_id"],
  },
  "file-draft": {
    method: "POST",
    agentPath: "/v1/promptops/file-draft",
    requestSchema: "PromptDraft",
    responseSchema: "PromptReceipt",
  },
  "draft-from-version": {
    method: "POST",
    agentPath: "/v1/promptops/draft-from-version",
    requestSchema: "PromptDraftFromVersion",
    responseSchema: "PromptReceipt",
  },
  "render-preview": {
    method: "POST",
    agentPath: "/v1/promptops/render-preview",
    requestSchema: "PromptRenderInput",
    responseSchema: "PromptRendered",
  },
  "import-preview": {
    method: "POST",
    agentPath: "/v1/promptops/import-preview",
    requestSchema: "PromptImportPreviewInput",
    responseSchema: "PromptImportPreview",
  },
  import: {
    method: "POST",
    agentPath: "/v1/promptops/import",
    requestSchema: "PromptImport",
    responseSchema: "PromptReceipt",
  },
  "release-preview": {
    method: "POST",
    agentPath: "/v1/promptops/release-preview",
    requestSchema: "PromptReleaseTarget",
    responseSchema: "PromptReleasePreview",
  },
  releases: {
    method: "POST",
    agentPath: "/v1/promptops/releases",
    requestSchema: "PromptRelease",
    responseSchema: "PromptReceipt",
  },
};

export function isPromptOpsRoute(route: string): boolean {
  return (
    route === "analysis/prompt-starters" ||
    route === "platform/models/prompt-starters" ||
    route.startsWith("platform/promptops/")
  );
}

async function readBoundedResponse(response: Response): Promise<unknown> {
  if (!response.body) throw new ApplicationError("unavailable", "提示词服务响应为空。");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > PROMPTOPS_RESPONSE_LIMIT)
        throw new ApplicationError("unavailable", "提示词服务响应超出上限。");
      chunks.push(value);
    }
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
  } catch (error) {
    await reader.cancel().catch(() => undefined);
    if (error instanceof ApplicationError) throw error;
    throw new ApplicationError("unavailable", "提示词服务响应格式异常。");
  } finally {
    reader.releaseLock();
  }
}

export async function handlePromptOpsRequest(request: Request, token: string): Promise<Response> {
  try {
    const url = new URL(request.url);
    const route = url.pathname.slice("/api/web/v1/".length);
    const serviceToken = process.env.COMPASS_AGENT_SERVICE_TOKEN;
    if (!serviceToken) reject("unavailable");

    // 1. 业务启动卡片投影（精确匹配，先于 analysis/models 通配路由）
    if (route === "analysis/prompt-starters" || route === "platform/models/prompt-starters") {
      if (request.method !== "GET") reject("not_found");
      if (new Set(url.searchParams.keys()).size !== url.searchParams.size)
        reject("validation_failed");
      const rawQuery = Object.fromEntries(url.searchParams);
      const isChat = route === "analysis/prompt-starters";
      const authorized = isChat
        ? await execute(token, "query", ({ models }) =>
            models.authorize(token, {
              kind: "tenant",
              purpose: "chat",
              ...scopeQuery.parse(rawQuery),
            }),
          )
        : await (async () => {
            if (Object.keys(rawQuery).length > 0) reject("validation_failed");
            return execute(token, "query", ({ models }) =>
              models.authorize(token, { kind: "platform", purpose: "test" }),
            );
          })();

      const upstream = await fetch(
        new URL("/v1/prompt-starters", process.env.AGENT_API_URL ?? "http://127.0.0.1:8102"),
        {
          method: "GET",
          cache: "no-store",
          redirect: "error",
          signal: AbortSignal.any([request.signal, AbortSignal.timeout(15_000)]),
          headers: {
            Authorization: `Bearer ${serviceToken}`,
            "X-Compass-Context": Buffer.from(JSON.stringify(authorized.value)).toString(
              "base64url",
            ),
            Accept: "application/json",
          },
        },
      );
      const headers = {
        ...privateHeaders,
        ...traceHeaders(upstream.headers),
        "X-Compass-View-Revision": authorized.viewRevision,
      };
      const payload = await readBoundedResponse(upstream);
      if (!upstream.ok) return forwardDomainError(payload, upstream.status, headers);
      if (!isModelContract("PromptStarterCards", payload)) reject("unavailable");
      return Response.json(payload, { status: upstream.status, headers });
    }

    // 2. 平台提示词管理接口（13 个端点，统一要求平台管理员 promptops_manage 权限）
    const action = route.slice("platform/promptops/".length);
    const spec = PROMPTOPS_ENDPOINTS[action];
    if (!spec || spec.method !== request.method) reject("not_found");

    if (request.method === "POST") {
      requireSameOrigin(request);
      requireCsrf(request, token);
      if (url.searchParams.size > 0) reject("validation_failed");
    } else if (new Set(url.searchParams.keys()).size !== url.searchParams.size) {
      reject("validation_failed");
    }

    // 先在独立短只读事务内完成平台管理员鉴权，再解析和校验请求体，防止未授权调用方借 422 探测端点
    const authorized = await execute(token, "query", ({ models }) =>
      models.authorize(token, { kind: "platform", purpose: "promptops_manage" }),
    );

    const queryEntries = Object.fromEntries(url.searchParams);
    if (spec.method === "GET") {
      const allowed = spec.allowedQuery ?? [];
      if (Object.keys(queryEntries).some((key) => !allowed.includes(key)))
        reject("validation_failed");
    }

    const rawBody =
      spec.method === "POST" ? await readJson(request, PROMPTOPS_BODY_LIMIT) : undefined;
    // 单文件正文超过 256 KiB UTF-8 字节上限时明确返回 413 prompt_too_large，而非落入 422
    if (
      rawBody &&
      typeof rawBody === "object" &&
      "body" in rawBody &&
      typeof (rawBody as Record<string, unknown>).body === "string" &&
      Buffer.byteLength((rawBody as Record<string, unknown>).body as string, "utf8") > 256 * 1024
    ) {
      return Response.json(
        {
          error: {
            code: "prompt_too_large",
            message: MODEL_ERRORS.prompt_too_large.message,
          },
        },
        {
          status: 413,
          headers: { ...privateHeaders, "X-Compass-View-Revision": authorized.viewRevision },
        },
      );
    }
    if (spec.requestSchema && !isModelContract(spec.requestSchema, rawBody)) {
      reject("validation_failed");
    }

    const target = new URL(spec.agentPath, process.env.AGENT_API_URL ?? "http://127.0.0.1:8102");
    if (spec.method === "GET") {
      for (const [k, v] of Object.entries(queryEntries)) target.searchParams.set(k, v);
    }

    const upstream = await fetch(target, {
      method: spec.method,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(30_000)]),
      headers: {
        Authorization: `Bearer ${serviceToken}`,
        "X-Compass-Context": Buffer.from(JSON.stringify(authorized.value)).toString("base64url"),
        Accept: "application/json",
        ...(spec.method === "POST" ? { "Content-Type": "application/json" } : {}),
      },
      ...(spec.method === "POST" ? { body: JSON.stringify(rawBody) } : {}),
    });

    const headers = {
      ...privateHeaders,
      ...traceHeaders(upstream.headers),
      "X-Compass-View-Revision": authorized.viewRevision,
    };
    const payload = await readBoundedResponse(upstream);
    if (!upstream.ok) return forwardDomainError(payload, upstream.status, headers);
    if (!isModelContract(spec.responseSchema, payload)) reject("unavailable");
    return Response.json(payload, { status: upstream.status, headers });
  } catch (error) {
    return errorResponse(error);
  }
}

/** 允许向管理端透传的受控结构化冲突/校验明细键白名单（防透传任意未登记内部对象）。 */
const SAFE_DETAIL_KEYS = new Set([
  "path",
  "issues",
  "expectedEditRev",
  "actualEditRev",
  "baseEpoch",
  "activeEpoch",
  "conflictWith",
  "missingPaths",
  "stalePaths",
  "conflicts",
]);

function pickSafeDetail(raw: unknown): Record<string, unknown> | undefined {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return undefined;
  const filtered: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
    if (SAFE_DETAIL_KEYS.has(k)) filtered[k] = v;
  }
  return Object.keys(filtered).length > 0 ? filtered : undefined;
}

/** 仅透传已登记且通过结构校验的 PromptOps 领域错误，拒绝泄露未知错误码或内部异常。 */
function forwardDomainError(
  payload: unknown,
  status: number,
  headers: Record<string, string>,
): Response {
  const errObj =
    payload &&
    typeof payload === "object" &&
    "error" in payload &&
    payload.error &&
    typeof payload.error === "object"
      ? (payload.error as Record<string, unknown>)
      : null;
  if (
    errObj &&
    typeof errObj.code === "string" &&
    Object.hasOwn(MODEL_ERRORS, errObj.code) &&
    [403, 404, 409, 413, 422, 503].includes(status)
  ) {
    const code = errObj.code as keyof typeof MODEL_ERRORS;
    const safeDetail = pickSafeDetail(errObj.detail);
    return Response.json(
      {
        error: {
          code,
          message: MODEL_ERRORS[code].message,
          ...(typeof errObj.requestId === "string" ? { requestId: errObj.requestId } : {}),
          ...(typeof errObj.currentVersion === "number"
            ? { currentVersion: errObj.currentVersion }
            : {}),
          ...(safeDetail ? { detail: safeDetail } : {}),
        },
      },
      { status, headers },
    );
  }
  return errorResponse(new ApplicationError("unavailable", "提示词服务暂时不可用。"));
}
