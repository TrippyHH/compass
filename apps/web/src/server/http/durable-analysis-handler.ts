import "server-only";
import { z } from "zod";
import { uuid } from "../../contracts/web";
import { traceHeaders } from "../../contracts/trace-context";
import { agentResponse, readAgentResponses } from "../../contracts/agent-response";
import { isModelContract } from "../../contracts/model-contract";
import { execute } from "../composition";
import { reject } from "../platform/errors";
import { errorResponse, privateHeaders, readJson } from "./responses";
import { requireCsrf, requireSameOrigin } from "./security";

export function isDurableAnalysisRoute(route: string, request: Request) {
  return (
    route === "analysis/runtime/usage" ||
    /^analysis\/sessions(?:\/|$)/.test(route) ||
    /^analysis\/runs\/[^/]+\/(events|pause|resume|decisions|reconcile|waits|timeline)(?:\/|$)/.test(
      route,
    ) ||
    (/^analysis\/runs\/[^/]+\/cancel$/.test(route) &&
      request.headers.get("x-compass-run-version") === "2")
  );
}
export async function handleDurableAnalysis(request: Request, token: string) {
  try {
    const url = new URL(request.url),
      route = url.pathname.slice("/api/web/v1/".length);
    const parts = route.split("/");
    let contract = "",
      result = "",
      streaming = false;
    if (route === "analysis/runtime/usage" && request.method === "GET") result = "RuntimeUsage";
    else if (route === "analysis/sessions" && request.method === "GET") result = "SessionList";
    else if (route === "analysis/sessions/submit" && request.method === "POST") {
      contract = "SessionSubmit";
      result = "SessionAccepted";
    } else if (parts.length === 4 && parts[1] === "sessions") {
      uuid.parse(parts[2]);
      if (parts[3] === "messages" && request.method === "GET") result = "AgentResponse";
      else if (parts[3] === "context-reset" && request.method === "POST") {
        contract = "ControlCommand";
        result = "ControlReceipt";
      }
    } else if (parts[1] === "runs") {
      uuid.parse(parts[2]);
      if (parts.length === 4 && parts[3] === "timeline" && request.method === "GET")
        result = "RuntimeTimeline";
      else if (parts.length === 4 && parts[3] === "events" && request.method === "GET") {
        result = "AgentResponse";
        streaming = true;
      } else if (
        parts.length === 4 &&
        ["pause", "resume", "cancel", "decisions", "reconcile"].includes(parts[3]) &&
        request.method === "POST"
      ) {
        contract =
          parts[3] === "decisions"
            ? "DecisionCommand"
            : parts[3] === "reconcile"
              ? "ReconcileCommand"
              : "ControlCommand";
        result = "ControlReceipt";
      } else if (parts.length === 5 && parts[3] === "waits" && request.method === "GET") {
        uuid.parse(parts[4]);
        result = "WaitView";
      }
    }
    if (!result) reject("not_found");
    if (request.method !== "GET") {
      requireSameOrigin(request);
      requireCsrf(request, token);
    }
    if (new Set(url.searchParams.keys()).size !== url.searchParams.size)
      reject("validation_failed");
    const raw =
      request.method === "GET" ? Object.fromEntries(url.searchParams) : await readJson(request);
    const scope = z.object({ tenantId: uuid, workspaceId: uuid }).parse(raw);
    const command = Object.fromEntries(
      Object.entries(raw as Record<string, unknown>).filter(
        ([key]) => !["tenantId", "workspaceId"].includes(key),
      ),
    );
    if (contract && !isModelContract(contract, command)) reject("validation_failed");
    if (!contract) {
      const allowed =
        route === "analysis/sessions"
          ? ["limit", "cursor"]
          : parts[3] === "messages"
            ? ["cursor", "runId"]
            : streaming
              ? ["after"]
              : [];
      if (
        Object.keys(command).some((key) => !allowed.includes(key)) ||
        Object.values(command).some((value) => typeof value !== "string" || value.length > 500)
      )
        reject("validation_failed");
    }
    const { value: context, viewRevision } = await execute(token, "query", ({ models }) =>
      models.authorize(
        token,
        result === "RuntimeTimeline"
          ? { kind: "platform", purpose: "runtime_diagnostics" }
          : {
              kind: "tenant",
              purpose: result === "RuntimeUsage" ? "runtime_usage" : "chat",
              ...scope,
            },
      ),
    );
    const serviceToken = process.env.COMPASS_AGENT_SERVICE_TOKEN;
    if (!serviceToken) reject("unavailable");
    const target = new URL(`/v1/${route}`, process.env.AGENT_API_URL ?? "http://127.0.0.1:8102");
    if (!contract)
      for (const [key, value] of Object.entries(command))
        target.searchParams.set(key, String(value));
    const upstream = await fetch(target, {
      method: request.method,
      cache: "no-store",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(streaming ? 65000 : 15000)]),
      headers: {
        Authorization: `Bearer ${serviceToken}`,
        "X-Compass-Context": Buffer.from(JSON.stringify(context)).toString("base64url"),
        "Content-Type": "application/json",
      },
      ...(contract ? { body: JSON.stringify(command) } : {}),
    });
    const headers = {
      ...privateHeaders,
      ...traceHeaders(upstream.headers),
      "X-Compass-View-Revision": viewRevision,
    };
    if (!upstream.ok) {
      const body = await upstream.json().catch(() => null);
      if (
        upstream.status === 409 &&
        result === "ControlReceipt" &&
        isModelContract("ControlReceipt", body) &&
        body.code === "approval_expired"
      )
        return Response.json(body, { status: 409, headers });
      if (
        isModelContract("ModelErrorResponse", body) &&
        [403, 404, 409, 410, 422, 429].includes(upstream.status)
      )
        return Response.json(
          {
            error: {
              code: body.error.code,
              currentVersion: body.error.currentVersion,
              message:
                upstream.status === 403
                  ? "当前权限不足。"
                  : upstream.status === 429
                    ? "当前任务已满，请稍后重试。你的问题已保留。"
                    : upstream.status === 404
                      ? "未找到会话或任务。"
                      : "任务状态已更新，请重新加载后操作。",
            },
          },
          {
            status: upstream.status,
            headers: { ...headers, ...(upstream.status === 429 ? { "Retry-After": "1" } : {}) },
          },
        );
      reject("unavailable");
    }
    if (streaming) {
      if (!upstream.body || !upstream.headers.get("content-type")?.includes("text/event-stream"))
        reject("unavailable");
      const source = readAgentResponses(upstream.body, request.signal),
        encoder = new TextEncoder();
      const body = new ReadableStream<Uint8Array>({
        async pull(controller) {
          try {
            const item = await source.next();
            if (item.done) {
              controller.close();
              return;
            }
            if (item.value.cursors[0].runId !== parts[2]) throw new Error("Run mismatch");
            controller.enqueue(
              encoder.encode(
                `id: ${parts[2]}:${item.value.cursors[0].seq}\nevent: agent\ndata: ${JSON.stringify(item.value)}\n\n`,
              ),
            );
          } catch {
            controller.error(new Error("运行响应读取失败"));
          }
        },
        async cancel() {
          await source.return(undefined);
        },
      });
      return new Response(body, {
        headers: { ...headers, "Content-Type": "text/event-stream", "X-Accel-Buffering": "no" },
      });
    }
    const data = await readJson(
      new Request("http://internal/response", {
        method: "POST",
        body: upstream.body,
        duplex: "half",
      } as RequestInit),
      8 * 1024 * 1024,
    );
    if (!isModelContract(result, data)) reject("unavailable");
    if (result === "AgentResponse") agentResponse(data);
    return Response.json(data, { status: upstream.status, headers });
  } catch (error) {
    return errorResponse(error);
  }
}
