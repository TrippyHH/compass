import type { TransactionMode } from "../platform/db";
import type { WebUseCases } from "../composition";
import type { AgentTrustedContext } from "../../contracts/models";
import { analysisAgentClient, relayRunPackets } from "../analysis-agent-client";
import { observationHeaders, readObservationHeaders } from "../model-agent-client";
import {
  analysisAdhocRequest,
  analysisCancelRequest,
  analysisRetailScope,
  analysisRunStart,
} from "../../contracts/analysis-run";
import { reject } from "../platform/errors";
import { jsonResponse, privateHeaders } from "./responses";
import * as dto from "../../contracts/models";

type Execute = <T>(
  token: string,
  mode: TransactionMode,
  work: (services: WebUseCases) => Promise<T>,
) => Promise<{ value: T; viewRevision: string }>;

export type AnalysisRunRouteInput = {
  request: Request;
  token: string;
  method: string;
  path: string[];
  body: unknown;
  execute: Execute;
};

/** 识别分析 Run 的启动/终止与受控临时查数路由。 */
export function isAnalysisRunRoute(path: string[]): boolean {
  if (path[0] !== "analysis") return false;
  if (path[1] === "retail" && path.length === 3)
    return path[2] === "catalog" || path[2] === "query";
  if (path[1] !== "runs") return false;
  return path.length === 2 || (path.length === 4 && path[3] === "cancel");
}

/** 复用模型权限服务：有效工作区 + module.analysis + models.invoke。 */
async function authorize(
  execute: Execute,
  token: string,
  tenantId: string,
  workspaceId: string,
): Promise<{ context: AgentTrustedContext; revision: string }> {
  const result = await execute(token, "query", ({ models }) =>
    models.authorize(token, { kind: "tenant", purpose: "chat" }, { tenantId, workspaceId }),
  );
  return { context: result.value, revision: result.viewRevision };
}

/** 浏览器断开或超时都会中止上游 fetch，Agent 随后走同一清理路径。 */
function signalFor(request: Request, timeoutMs: number): AbortSignal {
  return AbortSignal.any([request.signal, AbortSignal.timeout(timeoutMs)]);
}

export async function handleAnalysisRunRoute(
  input: AnalysisRunRouteInput,
): Promise<Response | null> {
  /** 处理启动/终止；不匹配时返回 null，由统一 404 兜底。 */

  const { request, token, method, path, body, execute } = input;
  if (!isAnalysisRunRoute(path)) return null;

  if (path.length === 2) {
    if (method !== "POST") return null;
    const value = analysisRunStart.parse(body);
    // 鉴权事务结束后才出站；浏览器提供的租户/工作区不进入 Agent 入参。
    const authorized = await authorize(execute, token, value.tenantId, value.workspaceId);
    const upstream = await analysisAgentClient.openRun(
      authorized.context,
      {
        request_id: value.request_id,
        question: value.question,
        history: value.history,
        selection: value.selection,
        constraints: value.constraints,
      },
      signalFor(request, 195_000),
    );
    // SSE 响应同样 no-store；trace 头只透传服务端校验过的值。
    return new Response(relayRunPackets(upstream, value.request_id), {
      status: 200,
      headers: {
        ...privateHeaders,
        "Content-Type": "text/event-stream; charset=utf-8",
        "X-Accel-Buffering": "no",
        "X-Compass-View-Revision": authorized.revision,
        ...observationHeaders(readObservationHeaders(upstream)),
      },
    });
  }

  if (path[1] === "retail" && path[2] === "catalog") {
    if (method !== "GET") return null;
    const url = new URL(request.url);
    const scope = analysisRetailScope.parse({
      tenantId: url.searchParams.get("tenantId"),
      workspaceId: url.searchParams.get("workspaceId"),
    });
    const authorized = await authorize(execute, token, scope.tenantId, scope.workspaceId);
    const catalog = await analysisAgentClient.retailCatalog(
      authorized.context,
      signalFor(request, 10_000),
    );
    return jsonResponse(catalog, authorized.revision);
  }

  if (path[1] === "retail" && path[2] === "query") {
    if (method !== "POST") return null;
    const value = analysisAdhocRequest.parse(body);
    const authorized = await authorize(execute, token, value.tenantId, value.workspaceId);
    const result = await analysisAgentClient.retailQuery(
      authorized.context,
      value.sql,
      signalFor(request, 20_000),
    );
    return jsonResponse(result, authorized.revision);
  }

  if (path.length === 4 && path[3] === "cancel") {
    if (method !== "POST") return null;
    const runId = dto.uuid.parse(path[2]);
    const value = analysisCancelRequest.parse(body);
    const authorized = await authorize(execute, token, value.tenantId, value.workspaceId);
    // 终止请求单独限时 5 秒；原进度流仍由 Agent 返回终态。
    const ack = await analysisAgentClient.cancelRun(
      authorized.context,
      runId,
      signalFor(request, 5_000),
    );
    return jsonResponse(
      ack,
      authorized.revision,
      ack.status === "accepted" ? 202 : 200,
      undefined,
      { "X-Compass-Run-Id": runId },
    );
  }

  reject("not_found");
}
