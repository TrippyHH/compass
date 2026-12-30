import { fetch } from "undici";
import { object, requireThat, type Principal, type Tool, type Obj, Denied } from "./policy.ts";
import { dispatcher, endpointPolicy, port, sign, unseal } from "./security.ts";
import { views } from "./builtin.ts";
const inflight = new Map<string, number>();
export const protocol = "2025-06-18";
type Server = Pick<Tool, "builtin" | "slug" | "endpoint" | "credential">;
export async function remote(
  p: Principal,
  t: Server,
  method: string,
  params: Obj = {},
  key = "",
  signal?: AbortSignal,
  probeSecret?: string,
) {
  const route = t.builtin
    ? new URL(t.endpoint, "http://127.0.0.1:" + port)
    : endpointPolicy(t.endpoint);
  const id = p.tenantId + ":" + t.slug;
  const active = inflight.get(id) || 0;
  requireThat(active < 8, "upstream_busy", 503);
  inflight.set(id, active + 1);
  const agent = t.builtin ? undefined : dispatcher(route);
  const deadline = AbortSignal.timeout(6000);
  const stop = signal ? AbortSignal.any([signal, deadline]) : deadline;
  let secret = "";
  try {
    // 只在网络调用前解封上游凭据，永远不复制入站 Authorization。
    const headers: Record<string, string> = {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      "MCP-Protocol-Version": protocol,
    };
    if (t.builtin) headers["X-MCP-Subject-Assertion"] = sign(p, t.slug);
    else {
      secret = probeSecret ?? (t.credential ? unseal(t.credential, id) : "");
      if (secret) headers.Authorization = "Bearer " + secret;
    }
    if (key) headers["Idempotency-Key"] = key;
    async function rpc(method: string, params: Obj, sequence?: number): Promise<Obj> {
      const res = await fetch(route, {
        method: "POST",
        headers,
        signal: stop,
        dispatcher: agent,
        redirect: "error",
        body: JSON.stringify({ jsonrpc: "2.0", id: sequence, method, params }),
      });
      requireThat(res.ok, "upstream_error", 502);
      const session = res.headers.get("mcp-session-id");
      if (session) headers["Mcp-Session-Id"] = session;
      if (sequence === undefined) {
        await res.body?.cancel();
        return {};
      }
      let text = "";
      const decoder = new TextDecoder();
      if (res.body)
        for await (const b of res.body) {
          text += decoder.decode(b, { stream: true });
          requireThat(text.length <= 2_000_000, "result_limit", 413);
        }
      text += decoder.decode();
      // 仅解析对应请求的结果，上游反向 sampling/请求没有执行入口。
      const rows = res.headers.get("content-type")?.includes("text/event-stream")
        ? text
            .split(/\r?\n/)
            .filter((s) => s.startsWith("data:"))
            .map((s) => s.slice(5))
        : [text];
      for (let line of rows) {
        if (secret) line = line.replaceAll(secret, "***");
        const frame = JSON.parse(line);
        requireThat(!frame.method || frame.id === undefined, "reverse_call_disabled");
        if (frame.id === sequence) {
          if (method === "resources/list" && frame.error?.code === -32601) return { resources: [] };
          requireThat(!frame.error && frame.result, "upstream_error", 502);
          return object(frame.result);
        }
      }
      throw new Denied("invalid_upstream", 502);
    }
    if (!t.builtin) {
      const init = await rpc(
        "initialize",
        {
          protocolVersion: protocol,
          capabilities: {},
          clientInfo: { name: "compass", version: "1" },
        },
        1,
      );
      requireThat(init.protocolVersion === protocol, "unsupported_protocol", 422);
      await rpc("notifications/initialized", {});
    }
    return await rpc(method, params, 2);
  } catch (e) {
    // 调用方主动取消与网关等待上游超时必须分开，后者仍参与故障统计。
    if (signal?.aborted) throw new Denied("request_cancelled", 499);
    if (e instanceof Denied) throw e;
    throw new Denied("upstream_unavailable", 503);
  } finally {
    inflight.set(id, (inflight.get(id) || 1) - 1);
    if (agent) await agent.close();
  }
}
export async function inspect(p: Principal, t: Server, credential?: string, signal?: AbortSignal) {
  const r = await remote(p, t, "tools/list", {}, "", signal, credential);
  requireThat(Array.isArray(r.tools) && r.tools.length <= 256, "invalid_discovery", 422);
  return r.tools.map(object);
}
export async function resource(p: Principal, tools: Tool[], uri: string) {
  const t = tools.find(
    (t) =>
      t.risk === "L1" &&
      t.builtin &&
      views[t.slug] === uri &&
      object(object(t.definition._meta).ui).resourceUri === uri,
  );
  requireThat(t);
  return remote(p, t, "resources/read", { uri });
}
