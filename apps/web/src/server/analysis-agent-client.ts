import "server-only";
import { ApplicationError } from "./platform/errors";
import {
  parseAnalysisCancelAck,
  parseRunPacket,
  parseRunTimeline,
  parseRunDecision,
  parseRunStatus,
  parseRunUsage,
} from "../lib/analysis-run-contracts";
import {
  adhocQueryResponseSchema,
  retailCatalogSchema,
  workflowAssetPageSchema,
  workflowAssetViewSchema,
  workflowDraftViewSchema,
} from "../contracts/analysis-run";
import type {
  AdhocQueryResponse,
  AnalysisSessionDetail,
  AnalysisSessionView,
  RunDecisionView,
  AnalysisCancelAck,
  RetailCatalog,
  RunPacket,
  WorkflowAssetPage,
  WorkflowAssetView,
  WorkflowDraftView,
} from "../contracts/analysis-run";
import type { AgentTrustedContext } from "../contracts/models";

// 启动流总等待 195 秒（浏览器 200 秒）；单帧上限覆盖 Base64 CSV 与正常事件。
const TIMEOUT_MS = 195_000;
const MAX_FRAME_BYTES = 2 * 1024 * 1024;

function baseUrl(): string {
  return (process.env.AGENT_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
}

function serviceToken(): string {
  const token = process.env.COMPASS_AGENT_SERVICE_TOKEN;
  if (!token) throw new ApplicationError("unavailable", "分析服务尚未配置。");
  return token;
}

function headers(context: AgentTrustedContext, body: boolean): HeadersInit {
  return {
    Authorization: `Bearer ${serviceToken()}`,
    "X-Compass-Context": Buffer.from(JSON.stringify(context), "utf8").toString("base64url"),
    ...(body ? { "Content-Type": "application/json" } : {}),
  };
}

/** 把 Agent 的 HTTP 失败映射为 BFF 统一错误，隐藏上游细节。 */
async function failure(response: Response): Promise<never> {
  let message: string | undefined;
  try {
    const payload = (await response.json()) as { error?: { message?: string } };
    message = payload.error?.message;
  } catch {
    message = undefined;
  }
  if (response.status === 403) throw new ApplicationError("forbidden", "当前账号无权发起分析。");
  if (response.status === 404) throw new ApplicationError("not_found", "未找到可访问的分析任务。");
  if (response.status === 409)
    throw new ApplicationError("conflict", message ?? "当前工作区没有可用的零售只读连接。");
  if (response.status === 422)
    throw new ApplicationError("validation_failed", message ?? "请检查分析任务的输入。");
  if (response.status === 429)
    throw new ApplicationError("rate_limited", message ?? "分析任务较多，请稍后重试。");
  throw new ApplicationError("unavailable", "分析服务暂时不可用，请稍后重试。");
}

export type AgentRunStartBody = {
  request_id: string;
  session_id?: string | null;
  question: string;
  history: { question: string; answer: string }[];
  selection: { mode: "fixed" | "auto"; provider_id?: string };
  constraints: {
    plan: "auto" | "required";
    max_steps: number | null;
    timeout_seconds: number | null;
  };
  showcase?: "dynamic_workflow" | "budget_proposal" | "weekly_review" | null;
};

async function parseWorkflow<T>(
  response: Response,
  schema: { safeParse(value: unknown): { success: true; data: T } | { success: false } },
  label: string,
): Promise<T> {
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new ApplicationError("unavailable", `分析服务返回了无法解析的${label}。`);
  }
  const parsed = schema.safeParse(value);
  if (!parsed.success) throw new ApplicationError("unavailable", `${label}不符合契约。`);
  return parsed.data;
}

async function send(
  path: string,
  init: {
    method?: string;
    context: AgentTrustedContext;
    body?: unknown;
    signal?: AbortSignal;
  },
): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${baseUrl()}${path}`, {
      method: init.method ?? "POST",
      headers: headers(init.context, init.body !== undefined),
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      cache: "no-store",
      redirect: "error",
      signal: init.signal ?? AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new ApplicationError("unavailable", "分析服务暂时不可用，请稍后重试。");
  }
  if (!response.ok) await failure(response);
  return response;
}

/**
 * BFF 到 Agent 的最小客户端。启动流原样返回，终止回执先做 JSON Schema 校验；
 * 协议/顺序/终态校验在 `relayRunPackets` 中逐包完成。
 */
export const analysisAgentClient = {
  async getRunStatus(context: AgentTrustedContext, runId: string, signal: AbortSignal) {
    const response = await send(`/v1/analysis/runs/${runId}`, { method: "GET", context, signal });
    try {
      const status = parseRunStatus(await response.json());
      if (status.run_id !== runId) throw new Error("Mismatched run id");
      return status;
    } catch {
      throw new ApplicationError("unavailable", "运行状态响应不符合契约。");
    }
  },
  async getRunUsage(context: AgentTrustedContext, windowHours: number, signal: AbortSignal) {
    const response = await send(`/v1/analysis/usage?window_hours=${windowHours}`, {
      method: "GET",
      context,
      signal,
    });
    try {
      const result = parseRunUsage(await response.json());
      if (
        context.scope.kind !== "tenant" ||
        result.tenant_id !== context.scope.tenant_id ||
        result.workspace_id !== context.scope.workspace_id
      )
        throw new Error("Mismatched usage scope");
      return result;
    } catch {
      throw new ApplicationError("unavailable", "运行用量响应不符合契约。");
    }
  },
  async getRunTimeline(
    context: AgentTrustedContext,
    runId: string,
    after: number,
    signal: AbortSignal,
  ) {
    const response = await send(`/v1/analysis/runs/${runId}/timeline?after=${after}`, {
      method: "GET",
      context,
      signal,
    });
    try {
      const result = parseRunTimeline(await response.json());
      if (result.run_id !== runId) throw new Error("Mismatched run id");
      return result;
    } catch {
      throw new ApplicationError("unavailable", "运行时间线响应不符合契约。");
    }
  },
  async openRun(
    context: AgentTrustedContext,
    body: AgentRunStartBody,
    signal: AbortSignal,
  ): Promise<Response> {
    const response = await send("/v1/analysis/runs", { context, body, signal });
    if (!response.headers.get("content-type")?.startsWith("text/event-stream"))
      throw new ApplicationError("unavailable", "分析服务未返回进度流。");
    return response;
  },

  async openRunEvents(
    context: AgentTrustedContext,
    runId: string,
    after: number,
    signal: AbortSignal,
  ): Promise<Response> {
    const query = new URLSearchParams({ after: String(after) });
    const response = await send(`/v1/analysis/runs/${runId}/events?${query}`, {
      method: "GET",
      context,
      signal,
    });
    if (!response.headers.get("content-type")?.startsWith("text/event-stream"))
      throw new ApplicationError("unavailable", "分析服务未返回续接事件流。");
    return response;
  },

  async retailCatalog(context: AgentTrustedContext, signal: AbortSignal): Promise<RetailCatalog> {
    const response = await send("/v1/analysis/retail/catalog", { context, signal });
    let value: unknown;
    try {
      value = await response.json();
    } catch {
      throw new ApplicationError("unavailable", "分析服务返回了无法解析的目录。");
    }
    const parsed = retailCatalogSchema.safeParse(value);
    if (!parsed.success) throw new ApplicationError("unavailable", "零售授权目录不符合契约。");
    return parsed.data;
  },

  async retailQuery(
    context: AgentTrustedContext,
    sql: string,
    signal: AbortSignal,
  ): Promise<AdhocQueryResponse> {
    const response = await send("/v1/analysis/retail/query", {
      context,
      body: { sql },
      signal,
    });
    let value: unknown;
    try {
      value = await response.json();
    } catch {
      throw new ApplicationError("unavailable", "分析服务返回了无法解析的查询结果。");
    }
    const parsed = adhocQueryResponseSchema.safeParse(value);
    if (!parsed.success) throw new ApplicationError("unavailable", "临时查数结果不符合契约。");
    return parsed.data;
  },

  async listSessions(
    context: AgentTrustedContext,
    signal: AbortSignal,
  ): Promise<AnalysisSessionView[]> {
    const response = await send("/v1/analysis/sessions", {
      method: "GET",
      context,
      signal,
    });
    return (await response.json()) as AnalysisSessionView[];
  },

  async getSession(
    context: AgentTrustedContext,
    sessionId: string,
    signal: AbortSignal,
  ): Promise<AnalysisSessionDetail> {
    const response = await send(`/v1/analysis/sessions/${sessionId}`, {
      method: "GET",
      context,
      signal,
    });
    return (await response.json()) as AnalysisSessionDetail;
  },

  async decideRun(
    context: AgentTrustedContext,
    runId: string,
    decision: "approve" | "reject",
    waitId: string | undefined,
    signal: AbortSignal,
  ): Promise<RunDecisionView> {
    const response = await send(`/v1/analysis/runs/${runId}/decision`, {
      method: "POST",
      context,
      body: { decision, wait_id: waitId },
      signal,
    });
    try {
      const receipt = parseRunDecision(await response.json());
      // 只有原 Run 和原审批的有效回执才可驱动 Chat 续读。
      const expected = decision === "approve" ? "approved" : "rejected";
      if (
        receipt.run_id !== runId ||
        (waitId !== undefined && receipt.wait_id !== waitId) ||
        (receipt.status !== expected && receipt.status !== "expired") ||
        (receipt.status === "expired" && receipt.resume_after != null)
      ) {
        throw new Error("Mismatched decision receipt");
      }
      return receipt;
    } catch {
      throw new ApplicationError("unavailable", "分析服务返回的审批回执不符合契约。");
    }
  },

  async listWorkflows(
    context: AgentTrustedContext,
    params: URLSearchParams,
    signal: AbortSignal,
  ): Promise<WorkflowAssetPage> {
    const response = await send(`/v1/analysis/workflows?${params}`, {
      method: "GET",
      context,
      signal,
    });
    return parseWorkflow(response, workflowAssetPageSchema, "工作流列表");
  },

  async getWorkflow(
    context: AgentTrustedContext,
    assetId: string,
    signal: AbortSignal,
  ): Promise<WorkflowAssetView> {
    const response = await send(`/v1/analysis/workflows/${assetId}`, {
      method: "GET",
      context,
      signal,
    });
    return parseWorkflow(response, workflowAssetViewSchema, "工作流资产");
  },

  async patchWorkflow(
    context: AgentTrustedContext,
    assetId: string,
    body: unknown,
    signal: AbortSignal,
  ): Promise<WorkflowAssetView> {
    const response = await send(`/v1/analysis/workflows/${assetId}`, {
      method: "PATCH",
      context,
      body,
      signal,
    });
    return parseWorkflow(response, workflowAssetViewSchema, "工作流资产");
  },

  async getDraft(
    context: AgentTrustedContext,
    draftId: string,
    signal: AbortSignal,
  ): Promise<WorkflowDraftView> {
    const response = await send(`/v1/analysis/workflows/drafts/${draftId}`, {
      method: "GET",
      context,
      signal,
    });
    return parseWorkflow(response, workflowDraftViewSchema, "保存邀请");
  },

  async confirmDraft(
    context: AgentTrustedContext,
    draftId: string,
    name: string,
    signal: AbortSignal,
  ): Promise<WorkflowAssetView> {
    const response = await send(`/v1/analysis/workflows/drafts/${draftId}/confirm`, {
      context,
      body: { name },
      signal,
    });
    return parseWorkflow(response, workflowAssetViewSchema, "工作流资产");
  },

  async cancelRun(
    context: AgentTrustedContext,
    runId: string,
    signal: AbortSignal,
  ): Promise<AnalysisCancelAck> {
    const response = await send(`/v1/analysis/runs/${runId}/cancel`, {
      context,
      body: {},
      signal,
    });
    let value: unknown;
    try {
      value = await response.json();
    } catch {
      throw new ApplicationError("unavailable", "分析服务返回了无法解析的终止回执。");
    }
    try {
      return parseAnalysisCancelAck(value);
    } catch {
      throw new ApplicationError("unavailable", "分析服务终止回执不符合契约。");
    }
  },
};

/**
 * 校验 Agent SSE 并转发给浏览器。
 *
 * 规则：首包必须是 run.started；request_id/run_id 固定；seq 从 1 严格递增；
 * 终态只出现一次且之后不能再有包；EOF 必须干净。转发时按包重新编号，
 * 浏览器无需信任 Agent 的原始序号。
 */
export function relayRunPackets(
  upstream: Response,
  requestId: string,
  checkAccess?: () => Promise<unknown>,
): ReadableStream<Uint8Array> {
  const body = upstream.body;
  if (!body) throw new ApplicationError("unavailable", "分析服务未返回进度流。");
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const encoder = new TextEncoder();
  let buffer = "";
  let runId: string | null = null;
  let expectedSeq = 0;
  let outSeq = 0;
  let started = false;
  let finished = false;
  return new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true }).replaceAll("\r\n", "\n");
          if (buffer.length > MAX_FRAME_BYTES * 2) throw new Error("Run stream buffer exceeded");
          for (;;) {
            const boundary = buffer.indexOf("\n\n");
            if (boundary < 0) break;
            const frame = buffer.slice(0, boundary);
            buffer = buffer.slice(boundary + 2);
            if (frame.length > MAX_FRAME_BYTES) throw new Error("Run stream frame too large");
            const data = frame
              .split("\n")
              .filter((line) => line.startsWith("data:"))
              .map((line) => line.slice(5).trimStart())
              .join("\n");
            if (!data) continue;
            let packet: RunPacket;
            try {
              packet = parseRunPacket(JSON.parse(data));
            } catch {
              throw new Error("Invalid run packet");
            }
            if (packet.protocol !== "compass.run" || packet.version !== 1)
              throw new Error("Unsupported run protocol");
            if (packet.request_id !== requestId) throw new Error("Mismatched run request id");
            if (runId === null) runId = packet.run_id;
            else if (packet.run_id !== runId) throw new Error("Mismatched run id");
            // 顺序错误、重复终态或包类型不合法都直接中止下游流，页面按失败收口。
            if (packet.seq !== expectedSeq + 1) throw new Error("Run sequence must increase");
            expectedSeq = packet.seq;
            if (finished) throw new Error("Run packet after terminal");
            if (!started) {
              if (packet.event.type !== "run.started")
                throw new Error("Run stream must start with run.started");
              started = true;
            } else if (packet.event.type === "run.started") {
              throw new Error("Duplicate run.started");
            }
            if (packet.event.type === "run.finished") finished = true;
            outSeq += 1;
            const forwarded: RunPacket = { ...packet, seq: outSeq };
            // 撤权可能发生在连接建立之后，每个业务帧发送前重新检查当前会话。
            await checkAccess?.();
            controller.enqueue(encoder.encode(`data: ${JSON.stringify(forwarded)}\n\n`));
          }
        }
        // 只有干净 EOF 且已收到唯一终态才算完整；否则页面显示“结果待确认”。
        if (buffer.trim()) throw new Error("Truncated run stream");
        if (!started || !finished) throw new Error("Incomplete run stream");
        controller.close();
      } catch (error) {
        controller.error(error);
        await reader.cancel().catch(() => undefined);
      }
    },
    cancel(reason) {
      return reader.cancel(reason);
    },
  });
}

/** 校验断线续读流，保留 Agent 的持久 seq 作为浏览器恢复游标。 */
export function relayRunEventPackets(
  upstream: Response,
  runId: string,
  after: number,
  checkAccess?: () => Promise<unknown>,
): ReadableStream<Uint8Array> {
  const body = upstream.body;
  if (!body) throw new ApplicationError("unavailable", "分析服务未返回续接事件流。");
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const encoder = new TextEncoder();
  let buffer = "";
  let requestId: string | null = null;
  let expectedSeq = after;
  let received = false;
  let finished = false;
  let terminal = false;
  return new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true }).replaceAll("\r\n", "\n");
          if (buffer.length > MAX_FRAME_BYTES * 2) throw new Error("Run stream buffer exceeded");
          for (;;) {
            const boundary = buffer.indexOf("\n\n");
            if (boundary < 0) break;
            const frame = buffer.slice(0, boundary);
            buffer = buffer.slice(boundary + 2);
            if (frame.length > MAX_FRAME_BYTES) throw new Error("Run stream frame too large");
            const data = frame
              .split("\n")
              .filter((line) => line.startsWith("data:"))
              .map((line) => line.slice(5).trimStart())
              .join("\n");
            if (!data) continue;
            const packet = parseRunPacket(JSON.parse(data));
            if (packet.protocol !== "compass.run" || packet.version !== 1)
              throw new Error("Unsupported run protocol");
            if (packet.run_id !== runId) throw new Error("Mismatched run id");
            if (requestId === null) requestId = packet.request_id;
            else if (packet.request_id !== requestId) throw new Error("Mismatched request id");
            if (packet.seq !== expectedSeq + 1) throw new Error("Run sequence must increase");
            if (terminal) throw new Error("Run packet after terminal");
            if (packet.event.type === "run.started" && after > 0)
              throw new Error("Duplicate run.started during replay");
            expectedSeq = packet.seq;
            received = true;
            finished = packet.event.type === "run.finished";
            terminal =
              packet.event.type === "run.finished" && packet.event.result.status !== "waiting";
            // 使用原始提交序号，后续重连可精确从最后确认帧继续。
            await checkAccess?.();
            controller.enqueue(
              encoder.encode(`id: ${packet.seq}\ndata: ${JSON.stringify(packet)}\n\n`),
            );
          }
        }
        if (buffer.trim()) throw new Error("Truncated run stream");
        if (received && !finished) throw new Error("Incomplete run replay");
        controller.close();
      } catch {
        controller.error(new ApplicationError("unavailable", "分析进度续接失败，请重新连接。"));
        await reader.cancel().catch(() => undefined);
      }
    },
    cancel(reason) {
      return reader.cancel(reason);
    },
  });
}
