import "server-only";
import { z } from "zod";
import { isModelContract } from "../../contracts/model-contract";
import { uuid } from "../../contracts/web";
import { requestModelAgent } from "../agent-api";
import { execute } from "../composition";
import { reject } from "../platform/errors";
import { readJson } from "./responses";
import { requireSameOrigin, requireCsrf } from "./security";

// 先匹配白名单路由，再签发用途。客户端无法自填用户、租户角色或 Agent 地址。
const routes: Record<string, [string, string?]> = {
  "GET marketplace": ["PluginList"],
  "GET connections": ["PluginConnections"],
  "POST connections": ["PluginConnection", "PluginConnectionInput"],
  "PATCH connections/:id": ["PluginConnection", "PluginConnectionInput"],
  "DELETE connections/:id": ["", "McpConnectionDelete"],
  "POST connections/probe": ["PluginReport", "PluginProbe"],
  "GET catalog": ["PluginList"],
  "POST catalog": ["PluginItem", "PluginDraft"],
  "PATCH catalog/:id": ["PluginItem", "PluginDraft"],
  "POST catalog/:id/check": ["PluginItem", "PluginOperation"],
  "POST catalog/:id/submit": ["PluginItem", "PluginOperation"],
  "POST catalog/:id/review": ["PluginItem", "PluginOperation"],
  "POST catalog/:id/disable": ["PluginItem", "PluginOperation"],
};
export async function handlePlugins(request: Request, token: string, path: string[]) {
  const method = z.enum(["GET", "PATCH", "POST", "DELETE"]).parse(request.method);
  const route = method + " " + path.map((v) => (uuid.safeParse(v).success ? ":id" : v)).join("/");
  if (path.join("").includes(":") || !Object.hasOwn(routes, route)) reject("not_found");
  const [schema, body] = routes[route];
  const params = new URL(request.url).searchParams;
  if (new Set(params.keys()).size !== params.size) reject("validation_failed");
  const { review, ...scope } = z
    .strictObject({
      tenantId: uuid,
      workspaceId: uuid,
      review: z.enum(["tenant", "public"]).optional(),
    })
    .parse(Object.fromEntries(params));
  const moderation =
    route.endsWith("/review") ||
    route.endsWith("/disable") ||
    (route === "GET catalog" && Boolean(review));
  if (review && !moderation) reject("validation_failed");
  let input: unknown;
  if (method !== "GET") {
    requireSameOrigin(request);
    requireCsrf(request, token);
    input = await readJson(request, 128 * 1024);
    if (!body || !isModelContract(body, input)) reject("validation_failed");
  }
  const auth = await execute(token, "query", async ({ models }) => {
    const tenant = await models.authorize(token, {
      kind: "tenant",
      ...scope,
      purpose: moderation ? "plugin_review" : "plugin_use",
    });
    // 公共条目另验平台管理员。租户管理员只能处理本租户的私有条目。
    return review === "public"
      ? models.authorize(token, { kind: "platform", purpose: "plugin_review" })
      : tenant;
  });
  return requestModelAgent({
    method,
    path: "/v1/plugins/" + path.join("/"),
    input,
    schema,
    context: auth.value,
    revision: auth.viewRevision,
    signal: request.signal,
    timeoutMs: 12000,
  });
}
