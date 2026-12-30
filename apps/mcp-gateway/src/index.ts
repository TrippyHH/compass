import { serve } from "@hono/node-server";
import { Hono, type Context } from "hono";
import { bodyLimit } from "hono/body-limit";
import { streamSSE } from "hono/streaming";
import {
  object,
  requireThat,
  Denied,
  principal,
  visible,
  digest,
  type Principal,
  type Obj,
} from "./policy.ts";
import { pool, audit, catalog } from "./store.ts";
import { origin, port, ready, verify } from "./security.ts";
import { manage } from "./control.ts";
import { seed, upstream, views } from "./builtin.ts";
import { invoke, search } from "./governance.ts";
import { resource, protocol } from "./transport.ts";
const app = new Hono();
app.use("*", bodyLimit({ maxSize: 1048576 }));
app.use("*", async (c, next) => {
  c.header("Cache-Control", "private, no-store");
  const source = c.req.header("origin");
  requireThat(!source || source === new URL(origin).origin);
  requireThat(!c.req.header("x-compass-context") && !c.req.header("x-internal-context"));
  await next();
});
app.onError((e, c) => {
  const status =
    e instanceof Denied ? e.status : e.name === "ZodError" || e instanceof SyntaxError ? 422 : 503;
  if (status === 401)
    c.header(
      "WWW-Authenticate",
      'Bearer resource_metadata="' + origin + '/.well-known/oauth-protected-resource"',
    );
  if (status === 503)
    console.warn("gateway request failed", e.name, object(e).code ?? "unavailable");
  return c.json({ code: e instanceof Denied ? e.message : "gateway_unavailable" }, status as 503);
});
app.get("/healthz", (c) => c.json({ ok: true }));
app.get("/readyz", async (c) => {
  requireThat(ready, "not_configured", 503);
  await pool.query("select 1 from approvals limit 0");
  return c.json({ ok: true });
});
app.get("/.well-known/oauth-protected-resource", (c) =>
  c.json({
    resource: origin + "/mcp",
    bearer_methods_supported: ["header"],
    scopes_supported: ["tools"],
  }),
);
async function identity(c: Context, internal = false) {
  const auth = c.req.header("authorization") || "";
  requireThat(ready && auth.startsWith("Bearer "), "unauthorized", 401);
  const raw = auth.slice(7);
  if (!internal && raw.startsWith("cgw_live_")) {
    const r = (
      await pool.query(
        "SELECT subject FROM tokens WHERE digest=$1 AND revoked_at IS NULL AND expires_at>now()",
        [digest(raw)],
      )
    ).rows[0];
    requireThat(r, "unauthorized", 401);
    return principal.parse(r.subject);
  }
  return verify(raw);
}
app.all("/internal/v1/*", async (c) => {
  const p = await identity(c, true);
  await seed(p);
  const path = c.req.path.slice("/internal/v1/".length);
  const result = await manage(
    p,
    path,
    c.req.method,
    c.req.method === "GET" ? c.req.query() : object(await c.req.json()),
  );
  return typeof result === "string"
    ? c.body(result, 200, { "Content-Type": "text/csv; charset=utf-8" })
    : c.json(result);
});
function init(params: Obj) {
  return {
    protocolVersion: params.protocolVersion === "2025-03-26" ? "2025-03-26" : protocol,
    capabilities: { tools: { listChanged: false }, resources: {} },
    serverInfo: { name: "compass-mcp-gateway", version: "1.0.0" },
  };
}
app.post("/internal/upstreams/:slug/mcp", async (c) => {
  const slug = c.req.param("slug");
  const p = verify(c.req.header("X-MCP-Subject-Assertion") || "", slug);
  const { id, method, params } = await c.req.json();
  if (method === "notifications/initialized") return c.body(null, 202);
  const result =
    method === "initialize"
      ? init(object(params))
      : await upstream(p, slug, method, object(params), c.req.header("Idempotency-Key") || "");
  return c.json({ jsonrpc: "2.0", id, result });
});
const active = new Map<string, AbortController>();
async function dispatch(p: Principal, method: string, b: Obj, signal: AbortSignal, start: number) {
  if (method === "tools/call" && b.name !== "gateway_search_tools") {
    return await invoke(p, String(b.name), object(b.arguments), object(b._meta), signal, start);
  }
  await audit(p, method === "tools/call" ? "gateway_search_tools" : method, "allowed", {
    uri: b.uri,
    args: b.arguments,
  });
  const tools = (await catalog(p)).filter((t) => visible(p, t));
  if (method === "tools/list")
    return {
      tools: [
        {
          name: "gateway_search_tools",
          description: "按业务意图发现有权调用的工具",
          inputSchema: {
            type: "object",
            properties: {
              query: { type: "string" },
              topK: { type: "integer" },
              expand: { type: "boolean" },
            },
            required: ["query"],
          },
        },
        ...tools.map((t) => ({
          ...t.definition,
          name: t.name,
          _meta: {
            ...object(t.definition._meta),
            risk: t.risk,
            serverSlug: t.slug,
            remoteName: t.remote,
            schemaHash: t.hash,
            state: t.state,
          },
        })),
      ],
    };
  if (method === "tools/call") {
    const data = search(tools, object(b.arguments));
    return { content: [{ type: "text", text: JSON.stringify(data) }], structuredContent: data };
  }
  if (method === "resources/list")
    return {
      resources: tools
        .filter((t) => t.builtin && object(t.definition._meta).ui)
        .map((t) => ({ uri: views[t.slug], name: t.slug, mimeType: "text/html;profile=mcp-app" })),
    };
  if (method === "resources/read") return resource(p, tools, String(b.uri));
  if (method === "ping") return {};
  throw new Denied("method_not_found", 404);
}
app.all("/mcp", async (c) => {
  const start = performance.now();
  const p = await identity(c);
  const session = c.req.header("Mcp-Session-Id");
  const owner = digest(
    JSON.stringify([p.tenantId, p.workspaceId, p.userId, p.source, p.runId ?? null]),
  );
  const version = c.req.header("Mcp-Protocol-Version");
  if (session) {
    requireThat(
      (
        await pool.query(
          "SELECT 1 FROM sessions WHERE owner=$1 AND id::text=$2 AND expires_at>now()",
          [owner, session],
        )
      ).rowCount,
      "session_not_found",
      404,
    );
  }
  if (c.req.method === "DELETE") {
    requireThat(session);
    await pool.query("DELETE FROM sessions WHERE owner=$1 AND id=$2", [owner, session]);
    return c.body(null, 204);
  }
  if (c.req.method !== "POST") return c.body(null, 405, { Allow: "POST, DELETE" });
  const { method, id, params, jsonrpc } = await c.req.json();
  requireThat(jsonrpc === "2.0" && typeof method === "string", "invalid_request", 400);
  const b = object(params);
  if (method === "initialize") {
    await seed(p);
    const sid = (
      await pool.query(
        "INSERT INTO sessions(owner,expires_at) VALUES($1,now()+interval '1 hour') RETURNING id",
        [owner],
      )
    ).rows[0].id;
    c.header("Mcp-Session-Id", sid);
    await audit(p, method, "allowed", { sessionId: sid });
    return c.json({ jsonrpc, id, result: init(b) });
  }
  requireThat(session, "missing_session", 400);
  requireThat(!version || ["2025-03-26", protocol].includes(version), "invalid_version", 400);
  if (method.startsWith("notifications/")) {
    if (method === "notifications/cancelled") active.get(session + ":" + b.requestId)?.abort();
    return c.body(null, 202);
  }
  const key = session + ":" + id,
    controller = new AbortController();
  requireThat(!active.has(key), "repeated_request", 409);
  active.set(key, controller);
  const meta = object(b._meta);
  b._meta = { ...meta, sessionId: session };
  const execute = async () => {
    try {
      return {
        jsonrpc,
        id,
        result: await dispatch(
          p,
          method,
          b,
          AbortSignal.any([c.req.raw.signal, controller.signal]),
          start,
        ),
      };
    } catch (e) {
      const code = e instanceof Denied ? e.message : "gateway_unavailable";
      if (!(e instanceof Denied))
        console.warn("gateway dispatch failed", object(e).code ?? "unavailable");
      return method === "tools/call"
        ? {
            jsonrpc,
            id,
            result: {
              isError: true,
              // SDK 会按业务 outputSchema 校验所有结构化结果，错误码需独立于成功载荷。
              _meta: { code },
              content: [{ type: "text", text: code }],
            },
          }
        : {
            jsonrpc,
            id,
            error: { code: code === "method_not_found" ? -32601 : -32603, message: code },
          };
    } finally {
      active.delete(key);
    }
  };
  if (meta.progressToken !== undefined && c.req.header("accept")?.includes("text/event-stream")) {
    return streamSSE(c, async (stream) => {
      stream.onAbort(() => controller.abort());
      await stream.writeSSE({
        data: JSON.stringify({
          jsonrpc,
          method: "notifications/progress",
          params: { progressToken: meta.progressToken, progress: 0, total: 1 },
        }),
      });
      await stream.writeSSE({ data: JSON.stringify(await execute()) });
    });
  }
  return c.json(await execute());
});
serve({ fetch: app.fetch, port, hostname: process.env.MCP_GATEWAY_HOST || "127.0.0.1" });
