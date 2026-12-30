import "server-only";
import { createHmac } from "node:crypto";
import { z } from "zod";
import { uuid } from "../../contracts/web";
import { execute } from "../composition";
import { reject } from "../platform/errors";
import { privateHeaders, readJson } from "./responses";
import { requireCsrf, requireSameOrigin } from "./security";

const routes =
  /^(GET (overview|resources|quality|policies|tools\/:id\/versions|alerts|audit|approvals)|POST (app-bridge|servers(\/probe)?|tokens(\/:id\/(rotate|revoke))?|search\/dry-run|tools\/:id\/(lifecycle|resign-schema)|audit\/export)|PATCH (servers|alerts)\/:id|PUT policies)$/;
const board = "compass-dynamic-dashboard-mcp",
  bi = "data-profiling-bi-mcp";
const apps = new Map([
  ["ui://data-explorer/metric-drilldown", bi],
  ["ui://compass-dashboard/viewer", board],
]);
const bridge = z
  .object({
    serverSlug: z.enum([board, bi]),
    name: z.enum(["list_dashboards", "get_dashboard_spec", "drilldown_metric_anomaly"]),
    arguments: z.record(z.string(), z.unknown()),
  })
  .strict();
const csp =
  "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'\">";

export async function handleGateway(request: Request, token: string, path: string[]) {
  const method = request.method,
    suffix = path.join("/");
  const route = path.map((k) => (uuid.safeParse(k).success ? ":id" : k)).join("/");
  if (suffix.includes(":") || !routes.test(method + " " + route)) reject("not_found");
  const params = new URL(request.url).searchParams;
  if (new Set(params.keys()).size !== params.size) reject("validation_failed");
  const scope = {
    tenantId: uuid.parse(params.get("tenantId")),
    workspaceId: uuid.parse(params.get("workspaceId")),
  };
  params.delete("tenantId");
  params.delete("workspaceId");
  const traceId = params.get("traceId");
  if (suffix === "app-bridge") params.delete("traceId");
  if (method !== "GET") {
    requireSameOrigin(request);
    requireCsrf(request, token);
    if (params.size) reject("validation_failed");
  }
  const input = method === "GET" ? undefined : await readJson(request, 65536);
  const app = suffix === "resources" || suffix === "app-bridge";
  const call = suffix === "app-bridge" ? bridge.parse(input) : null;
  const uri = params.get("uri") ?? "",
    slug = call?.serverSlug ?? apps.get(uri);
  // 每个 App 只能使用它所属服务的只读方法。拒绝 iframe 自选服务端路径与身份。
  if (app && (!slug || (call && (slug === bi) !== (call.name === "drilldown_metric_anomaly"))))
    reject("validation_failed");
  const mode = app
    ? "app"
    : suffix === "audit/export"
      ? "export"
      : method === "GET" && ["audit", "alerts"].includes(suffix)
        ? "audit"
        : "manage";
  const { value, viewRevision } = await execute(token, "query", (ctx) =>
    ctx.authorizeGateway(token, scope, mode, slug === board),
  );
  const base = process.env.MCP_GATEWAY_URL,
    secret = process.env.MCP_GATEWAY_SERVICE_SECRET;
  if (!base || !secret || secret.length < 32) reject("unavailable");
  const claims = Buffer.from(
    JSON.stringify({
      ...value,
      source: app ? "mcp_app" : "console",
      aud: "compass-mcp-gateway:/mcp",
      exp: Math.floor(Date.now() / 1000) + 60,
      ...(app && uuid.safeParse(traceId).success ? { traceId } : {}),
    }),
  ).toString("base64url");
  const auth =
    "Bearer " + claims + "." + createHmac("sha256", secret).update(claims).digest("base64url");
  const headers = { ...privateHeaders, "X-Compass-View-Revision": viewRevision };
  let session = "";
  const send = (endpoint: string, method: string, body?: unknown) =>
    fetch(base + endpoint, {
      method,
      body: body === undefined ? undefined : JSON.stringify(body),
      headers: {
        "Content-Type": "application/json",
        Authorization: auth,
        ...(session ? { "Mcp-Session-Id": session, "MCP-Protocol-Version": "2025-06-18" } : {}),
      },
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(12000)]),
      cache: "no-store",
      redirect: "error",
    });
  if (!app) {
    const res = await send(
      "/internal/v1/" + suffix + (params.size ? "?" + params : ""),
      method,
      input,
    );
    if (!res.ok)
      return Response.json(
        {
          error: {
            code: (await res.json()).code,
            message: "网关操作未完成，请核对权限、参数与工具状态。",
          },
        },
        { status: res.status === 409 ? 409 : 422, headers },
      );
    if (mode === "export")
      return new Response(res.body, {
        headers: {
          ...headers,
          "Content-Type": "text/csv; charset=utf-8",
          "Content-Disposition": 'attachment; filename="gateway.csv"',
        },
      });
    return Response.json(await res.json(), { headers });
  }
  const protocol = "2025-06-18";
  try {
    const init = await send("/mcp", "POST", {
      id: 1,
      jsonrpc: "2.0",
      method: "initialize",
      params: {
        protocolVersion: protocol,
        capabilities: {},
        clientInfo: { name: "compass-web", version: "1" },
      },
    });
    session = init.headers.get("mcp-session-id") ?? "";
    if (!session || !init.ok || (await init.json()).result?.protocolVersion !== protocol)
      reject("unavailable");
    await send("/mcp", "POST", { jsonrpc: "2.0", method: "notifications/initialized" });
    const invocation = call
      ? {
          method: "tools/call",
          params: {
            name: "mcp_" + call.serverSlug.replaceAll("-", "_") + "__" + call.name,
            arguments: call.arguments,
          },
        }
      : { method: "resources/read", params: { uri } };
    const res = await send("/mcp", "POST", { id: 2, jsonrpc: "2.0", ...invocation });
    const result = (await res.json()).result;
    if (!result || result.isError)
      return Response.json(
        { error: { message: "网关治理策略已拦截本次工具调用（原因：权限或参数不符合策略）。" } },
        { status: 422, headers },
      );
    if (call) return Response.json({ data: result.structuredContent }, { headers });
    const doc = result.contents?.[0];
    if (
      doc?.uri !== uri ||
      doc.mimeType !== "text/html;profile=mcp-app" ||
      typeof doc.text !== "string" ||
      !doc.text.includes("<head>") ||
      doc.text.length > 256000
    )
      reject("unavailable");
    return Response.json({ html: doc.text.replace("<head>", "<head>" + csp) }, { headers });
  } finally {
    if (session) await send("/mcp", "DELETE").catch(() => undefined);
  }
}
