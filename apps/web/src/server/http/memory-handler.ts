import "server-only";
import { z } from "zod";
import { execute } from "../composition";
import { reject } from "../platform/errors";
import { errorResponse, jsonResponse, readJson } from "./responses";
import { tokenFromCookie, requireCsrf, requireSameOrigin } from "./security";

const fields = {
  content: z.string().trim().min(1).max(500),
  memory_type: z.string().min(1).max(40),
  entity_tags: z.array(z.string().trim().min(1).max(80)).max(8).optional(),
  valid_to: z.string().datetime({ offset: true }).nullable().optional(),
};
const create = z.object(fields).strict();
const edit = create.partial().extend({ reactivate: z.boolean().optional() }).strict();
const settings = z.object({ auto_extract_enabled: z.boolean() }).strict();
const filters = new Set([
  "q",
  "memory_type",
  "source_type",
  "source_run_id",
  "status_group",
  "limit",
  "tag",
]);

export async function handleMemory(request: Request, path: string[]) {
  try {
    const token = tokenFromCookie(request.headers.get("cookie"));
    if (!token) reject("unauthenticated");
    const method = request.method;
    const route = path.join("/");
    const writing = method !== "GET";
    const individual =
      path.length === 2 && path[0] === "items" && z.string().uuid().safeParse(path[1]).success;
    if (!(
      (route === "settings" && ["GET", "PUT"].includes(method)) ||
      (route === "items" && ["GET", "POST"].includes(method)) ||
      (individual && ["PATCH", "DELETE"].includes(method))
    ))
      reject("not_found");
    const params = new URL(request.url).searchParams;
    for (const key of params.keys()) {
      // 误写回执显式撤销，普通遗忘仍走不可逆清零。
      if (
        individual &&
        method === "DELETE" &&
        key === "undo" &&
        params.get(key) === "true" &&
        params.getAll(key).length === 1
      )
        continue;
      if (writing || route !== "items" || !filters.has(key) || params.getAll(key).length !== 1)
        reject("forbidden");
    }
    let body;
    if (writing) {
      requireSameOrigin(request);
      requireCsrf(request, token);
      const value = z.record(z.string(), z.unknown()).parse(await readJson(request));
      if (Object.keys(value).some((key) => /^(tenant|workspace|user|scope|source)/i.test(key)))
        reject("forbidden");
      if (method === "POST") body = { ...create.parse(value), source_type: "manual_ui" };
      else if (method === "PATCH") body = edit.parse(value);
      else if (method === "PUT") body = settings.parse(value);
      else z.object({}).strict().parse(value);
    }
    // 在数据库事务中确定身份，释放连接后再请求 Memory。浏览器提供的内部头一律丢弃。
    const { value: actor, viewRevision } = await execute(token, "query", ({ queries }) =>
      queries.personalWorkspace(token),
    );
    const base = process.env.MEMORY_API_URL,
      secret = process.env.MEMORY_INTERNAL_TOKEN;
    if (!base || !secret) reject("unavailable", "记忆服务未配置。");
    const url = new URL("/internal/v1/memory/" + route, base);
    url.search = params.toString();
    const response = await fetch(url, {
      method,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(3500),
      headers: {
        "Content-Type": "application/json",
        "X-Compass-Internal-Token": secret,
        "X-Compass-Tenant-Id": actor.tenantId,
        "X-Compass-Workspace-Id": actor.workspaceId,
        "X-Compass-User-Id": actor.userId,
      },
      body: JSON.stringify(body),
    });
    // 不泄露非本人条目是否存在，内部鉴权故障也不应让用户退出登录。
    if (response.status === 403 || (individual && response.status === 404))
      reject("forbidden", "没有权限操作这条记忆。");
    if (response.status === 409) reject("conflict", "记忆已变化，请刷新后再试。");
    if (response.status === 422) reject("validation_failed", "请检查内容、标签和有效期。");
    if (!response.ok) reject("unavailable", "记忆服务暂时不可用。");
    const result = await response.json();
    return jsonResponse(
      route === "items" && !writing
        ? { ...result, analysis_href: actor.analysisHref, workspace_name: actor.workspaceName }
        : result,
      viewRevision,
    );
  } catch (error) {
    return errorResponse(error);
  }
}
