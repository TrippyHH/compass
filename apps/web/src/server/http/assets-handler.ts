import "server-only";
import { isModelContract } from "../../contracts/model-contract";
import { uuid } from "../../contracts/web";
import { boundedJson, fetchAgent } from "../agent-transport";
import { execute } from "../composition";
import { reject, ApplicationError } from "../platform/errors";
import { privateHeaders, readJson } from "./responses";
import { requireCsrf, requireSameOrigin } from "./security";

// 只代理声明过的资产接口，拒绝任意服务路径。
const endpoints: Record<string, [string, string?]> = {
  "GET dashboards": ["DashboardList"],
  "GET dashboards/drafts": ["DashboardDrafts"],
  "POST dashboards/publish": ["DashboardDetail", "DashboardPublish"],
  "GET dashboards/:id": ["DashboardDetail"],
  "POST dashboards/:id/query": ["DashboardDetail", "DashboardQuery"],
  "POST dashboards/:id/refresh": ["DashboardDetail"],
  "GET reports": ["ReportList"],
  "GET reports/:id": ["ReportDetail"],
};

export async function handleAssets(request: Request, token: string, path: string[]) {
  const url = new URL(request.url);
  const suffix = path.join("/");
  const route = path
    .map((x) => (uuid.safeParse(x).success ? ":id" : /^csnp_[a-f0-9]{32}$/.test(x) ? ":ref" : x))
    .join("/");
  const method = request.method;
  if (suffix.includes(":") || !Object.hasOwn(endpoints, method + " " + route)) reject("not_found");
  const [schema, inputSchema] = endpoints[method + " " + route];
  const params = url.searchParams;
  if (new Set(params.keys()).size !== params.size) reject("validation_failed");
  const scope = {
    tenantId: uuid.parse(params.get("tenantId")),
    workspaceId: uuid.parse(params.get("workspaceId")),
  };
  params.delete("tenantId");
  params.delete("workspaceId");
  let input: unknown;
  if (method === "POST") {
    requireSameOrigin(request);
    requireCsrf(request, token);
    if (params.size) reject("validation_failed");
    if (inputSchema) {
      input = await readJson(request, 65536, true);
      if (!isModelContract(inputSchema, input)) reject("validation_failed");
    }
  }
  const { value: context, viewRevision } = await execute(token, "query", async ({ models }) =>
    models.authorize(token, { kind: "tenant", purpose: "asset_read", ...scope }),
  );
  const credential = process.env.COMPASS_AGENT_SERVICE_TOKEN;
  if (!credential) reject("unavailable");
  const unavailable = () => new ApplicationError("unavailable", "工作区资产服务暂不可用。");
  try {
    const res = await fetchAgent(
      {
        path: "/v1/" + suffix + (params.size ? "?" + params : ""),
        context,
        method,
        input,
      },
      credential,
      AbortSignal.any([request.signal, AbortSignal.timeout(15000)]),
    );
    const value = await boundedJson(res, unavailable);
    if (!res.ok && ![403, 404, 409, 422, 503].includes(res.status)) throw unavailable();
    if (!isModelContract(res.ok ? schema : "ModelErrorResponse", value)) throw unavailable();
    return Response.json(value, {
      status: res.status,
      headers: { ...privateHeaders, "X-Compass-View-Revision": viewRevision },
    });
  } catch {
    throw unavailable();
  }
}
