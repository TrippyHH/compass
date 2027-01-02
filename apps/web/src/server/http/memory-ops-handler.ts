import "server-only";
import { z } from "zod";
import { endpoint, id, recent } from "@/contracts/memory-ops";
import { execute } from "../composition";
import { reject } from "../platform/errors";
import { errorResponse, jsonResponse, readJson } from "./responses";
import { tokenFromCookie, requireSameOrigin, requireCsrf } from "./security";

export async function handleMemoryOps(request: Request, path: string[]) {
  try {
    const token = tokenFromCookie(request.headers.get("cookie"));
    if (!token) reject("unauthenticated");
    const route = endpoint(request.method, path);
    if (!route) reject("not_found");
    const params = new URL(request.url).searchParams;
    if (new Set(params.keys()).size !== params.size) reject("validation_failed");
    const scope = {
      tenantId: id.parse(params.get("tenantId")),
      workspaceId: id.parse(params.get("workspaceId")),
    };
    params.delete("tenantId");
    params.delete("workspaceId");
    (route.query ?? z.strictObject({})).parse(Object.fromEntries(params));
    let body;
    if (route.input) {
      requireSameOrigin(request);
      requireCsrf(request, token);
      body = JSON.stringify(route.input.parse(await readJson(request)));
    }
    const { value: userId, viewRevision } = await execute(token, "query", async ({ queries }) => {
      const session = await queries.session(token, scope);
      if (!session.capabilities.includes("module.admin.memory")) reject("forbidden");
      return session.user.id;
    });
    const base = process.env.MEMORY_API_URL,
      secret = process.env.MEMORY_INTERNAL_TOKEN;
    if (!base || !secret) reject("unavailable", "记忆服务未配置。");
    const headers = {
      "Content-Type": "application/json",
      "X-Compass-Internal-Token": secret,
      "X-Compass-Tenant-Id": scope.tenantId,
      "X-Compass-Workspace-Id": scope.workspaceId,
      "X-Compass-User-Id": userId,
      "X-Compass-Memory-Role": "workspace_admin",
    };
    const url = new URL("/internal/v1/memory/ops/" + path.join("/"), base);
    url.search = params.toString();
    const common = { headers, cache: "no-store", redirect: "error" } as const;
    // 近期提问来自独立服务。统计超时只影响右侧窗口，不能遮住持久记忆资产。
    async function windowStats() {
      try {
        if (!process.env.AGENT_API_URL) return null;
        const response = await fetch(
          new URL("/internal/v1/memory-ops/recent-prompts/stats", process.env.AGENT_API_URL),
          { ...common, signal: AbortSignal.timeout(1800) },
        );
        return response.ok ? recent.parse(await response.json()) : null;
      } catch {
        return null;
      }
    }
    const [response, stats] = await Promise.all([
      fetch(url, { ...common, method: request.method, body, signal: AbortSignal.timeout(10000) }),
      path[0] === "overview" ? windowStats() : null,
    ]);
    if (response.status === 409) {
      if (path[0] === "consolidations") {
        const conflict = z
          .object({
            detail: z.object({
              before: z.string().nullable(),
              blocking_successor: z.object({ content: z.string() }).nullable(),
            }),
          })
          .safeParse(await response.json());
        if (conflict.success)
          reject(
            "conflict",
            "无法回滚，原代表为「" +
              (conflict.data.detail.before ?? "已清零") +
              "」，后继为「" +
              (conflict.data.detail.blocking_successor?.content ?? "状态已变化") +
              "」。",
          );
      }
      reject("conflict", "状态已变化或回放条件未满足，请刷新核对。");
    }
    if (response.status === 422) reject("validation_failed", "请核对内容、有效期和操作条件。");
    if (response.status === 404) reject("not_found");
    if (!response.ok) reject("unavailable", "记忆运维暂不可用。");
    const parsed = route.out.safeParse(await response.json());
    if (!parsed.success) reject("unavailable", "记忆运维响应校验失败。");
    return jsonResponse(
      path[0] === "overview" ? { ...(parsed.data as object), recent: stats } : parsed.data,
      viewRevision,
    );
  } catch (error) {
    return errorResponse(error);
  }
}
