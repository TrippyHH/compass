import { afterEach, describe, expect, it, vi } from "vitest";
import { analysisRunStart } from "../src/contracts/analysis-run";
import { parseAnalysisCancelAck, parseRunPacket } from "../src/lib/analysis-run-contracts";
import { relayRunPackets } from "../src/server/analysis-agent-client";
import { isModelRoute } from "../src/server/http/model-routes";
import { handleAnalysisRunRoute } from "../src/server/http/analysis-run-handler";
import { ApplicationError } from "../src/server/platform/errors";
import {
  applyCancelAck,
  applyRunEvent,
  beginRun,
  failRun,
  markStopping,
  runErrorText,
} from "../src/client/analysis-run";
import type { RunPacket } from "../src/contracts/analysis-run";

const REQUEST_ID = "11111111-1111-4111-8111-111111111111";
const RUN_ID = "22222222-2222-4222-8222-222222222222";
const OTHER_RUN = "33333333-3333-4333-8333-333333333333";

function packet(seq: number, event: RunPacket["event"], runId = RUN_ID): RunPacket {
  return {
    protocol: "compass.run",
    version: 1,
    request_id: REQUEST_ID,
    run_id: runId,
    seq,
    event,
  };
}

const started = packet(1, {
  type: "run.started",
  status: "running",
  model: "",
  tools_enabled: true,
});
const toolStarted = packet(2, {
  type: "tool.started",
  step_id: "44444444-4444-4444-8444-444444444444",
  tool_call_id: "call-1",
  tool_name: "retail_sales",
  summary: "渠道汇总",
});
const toolFinished = packet(3, {
  type: "tool.finished",
  step_id: "44444444-4444-4444-8444-444444444444",
  tool_call_id: "call-1",
  status: "ok",
  summary: "渠道汇总：2 组",
});
const finished = packet(4, {
  type: "run.finished",
  result: { status: "completed", final_answer: "完成", file: { status: "none" } },
});

function upstream(packets: string[], end = true): Response {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const encoder = new TextEncoder();
      for (const chunk of packets) controller.enqueue(encoder.encode(chunk));
      if (end) controller.close();
    },
  });
  return new Response(stream, { headers: { "content-type": "text/event-stream" } });
}

function frame(value: unknown): string {
  return `data: ${JSON.stringify(value)}\n\n`;
}

async function read(stream: ReadableStream<Uint8Array>): Promise<RunPacket[]> {
  const text = await new Response(stream).text();
  return text
    .split("\n\n")
    .filter(Boolean)
    .map((item) => JSON.parse(item.replace(/^data: /, "")) as RunPacket);
}

describe("analysis run contracts", () => {
  it("rejects unknown browser fields and oversized history", () => {
    expect(() =>
      analysisRunStart.parse({
        tenantId: "11111111-1111-4111-8111-111111111111",
        workspaceId: "22222222-2222-4222-8222-222222222222",
        request_id: REQUEST_ID,
        question: "比较两周",
        history: [],
        selection: { mode: "auto" },
        trusted: true,
      }),
    ).toThrow();
    const history = Array.from({ length: 12 }, () => ({
      question: "问".repeat(2000),
      answer: "答".repeat(2000),
    }));
    expect(() =>
      analysisRunStart.parse({
        tenantId: "11111111-1111-4111-8111-111111111111",
        workspaceId: "22222222-2222-4222-8222-222222222222",
        request_id: REQUEST_ID,
        question: "比较两周",
        history,
        selection: { mode: "auto" },
      }),
    ).toThrow();
  });

  it("parses the run packet and cancel ack schemas", () => {
    expect(parseRunPacket(started).event.type).toBe("run.started");
    expect(parseAnalysisCancelAck({ run_id: RUN_ID, status: "accepted" }).status).toBe("accepted");
    expect(() => parseRunPacket({ ...started, protocol: "other" })).toThrow();
    expect(() => parseRunPacket({ ...started, event: { type: "unknown" } })).toThrow();
  });

  it("relays validated packets with a fresh downstream sequence", async () => {
    const output = await read(
      relayRunPackets(
        upstream([frame(started), frame(toolStarted), frame(toolFinished), frame(finished)]),
        REQUEST_ID,
      ),
    );
    expect(output.map((item) => item.seq)).toEqual([1, 2, 3, 4]);
    expect(output.map((item) => item.event.type)).toEqual([
      "run.started",
      "tool.started",
      "tool.finished",
      "run.finished",
    ]);
    expect(new Set(output.map((item) => item.run_id))).toEqual(new Set([RUN_ID]));
  });

  it("rejects a gap, a mismatched request or a stream without a terminal", async () => {
    await expect(
      read(relayRunPackets(upstream([frame(started), frame(finished)]), REQUEST_ID)),
    ).rejects.toThrow();
    await expect(
      read(relayRunPackets(upstream([frame({ ...started, request_id: OTHER_RUN })]), REQUEST_ID)),
    ).rejects.toThrow();
    await expect(
      read(relayRunPackets(upstream([frame(started), frame(toolStarted)]), REQUEST_ID)),
    ).rejects.toThrow();
    await expect(
      read(
        relayRunPackets(
          upstream([frame(started), frame({ ...toolStarted, run_id: OTHER_RUN })]),
          REQUEST_ID,
        ),
      ),
    ).rejects.toThrow();
    await expect(
      read(
        relayRunPackets(
          upstream([frame(started), frame(finished), frame(toolStarted)]),
          REQUEST_ID,
        ),
      ),
    ).rejects.toThrow();
  });
});

describe("analysis run state", () => {
  it("tracks tools, final answer and file by run", () => {
    let state = beginRun(REQUEST_ID);
    state = applyRunEvent(state, started);
    expect(state.phase).toBe("running");
    state = applyRunEvent(state, toolStarted);
    expect(state.tools).toEqual([
      expect.objectContaining({ id: "call-1", status: "running", summary: "渠道汇总" }),
    ]);
    state = applyRunEvent(state, toolFinished);
    expect(state.tools[0].status).toBe("ok");
    state = applyRunEvent(state, finished);
    expect(state.phase).toBe("completed");
    expect(state.finalAnswer).toBe("完成");
    expect(state.tools).toHaveLength(1);
  });

  it("closes running tools on cancel and reports cleanup", () => {
    let state = beginRun(REQUEST_ID);
    state = applyRunEvent(state, toolStarted);
    state = applyRunEvent(
      state,
      packet(2, {
        type: "run.finished",
        result: { status: "canceled", reason: "user", message: "已终止" },
      }),
    );
    expect(state.phase).toBe("canceled");
    expect(state.tools[0].status).toBe("error");
    expect(runErrorText(state.result)).toContain("终止");

    state = markStopping(beginRun(REQUEST_ID));
    expect(state.phase).toBe("stopping");
    state = applyCancelAck(state, { run_id: RUN_ID, status: "accepted" });
    expect(state.cancel).toBe("accepted");
    state = failRun(state, "连接中断");
    expect(state.phase).toBe("failed");
    expect(state.errorText).toBe("连接中断");
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("removed single-shot chat route", () => {
  it("no longer accepts the old models/calls POST path", () => {
    expect(isModelRoute(["models", "calls"])).toBe(false);
    expect(isModelRoute(["models", "calls", "record-id"])).toBe(true);
    expect(isModelRoute(["models", "available"])).toBe(true);
  });
});

describe("analysis run BFF route", () => {
  const TENANT = "11111111-1111-4111-8111-111111111111";
  const WORKSPACE = "22222222-2222-4222-8222-222222222222";

  function executeFor(spy: { scopes: unknown[] }, fail = false) {
    return (async (
      _token: string,
      _mode: string,
      work: (services: unknown) => Promise<unknown>,
    ) => {
      if (fail) throw new ApplicationError("forbidden", "当前账号无权发起分析。");
      const value = await work({
        models: {
          authorize: async (_token: string, _route: unknown, scope: unknown) => {
            spy.scopes.push(scope);
            return {
              actor_user_id: "actor",
              purpose: "chat",
              scope: { kind: "tenant", tenant_id: TENANT, workspace_id: WORKSPACE },
            };
          },
        },
      });
      return { value, viewRevision: "rev-1" };
    }) as never;
  }

  function input(body: unknown, path = ["analysis", "runs"], method = "POST") {
    return {
      request: new Request("http://127.0.0.1:3000/api/web/v1/analysis/runs", { method }),
      token: "session-token",
      method,
      path,
      body,
      execute: executeFor({ scopes: [] }),
    };
  }

  it("authorizes, strips scope and forwards a validated SSE stream", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const frames = [started, toolStarted, toolFinished, finished]
      .map((packet) => `data: ${JSON.stringify(packet)}\n\n`)
      .join("");
    const fetchMock = vi.fn(
      async () =>
        new Response(frames, {
          headers: { "content-type": "text/event-stream", "x-compass-trace-id": "a".repeat(32) },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const spy = { scopes: [] as unknown[] };
    const response = await handleAnalysisRunRoute({
      ...input({
        tenantId: TENANT,
        workspaceId: WORKSPACE,
        request_id: REQUEST_ID,
        question: "比较两段渠道",
        history: [],
        selection: { mode: "auto" },
      }),
      execute: executeFor(spy),
    });
    expect(response?.status).toBe(200);
    expect(response?.headers.get("cache-control")).toBe("private, no-store");
    expect(response?.headers.get("content-type")).toContain("text/event-stream");
    expect(response?.headers.get("x-compass-trace-id")).toBe("a".repeat(32));
    const text = await response!.text();
    expect(text).toContain('"run.finished"');
    expect(spy.scopes).toEqual([{ tenantId: TENANT, workspaceId: WORKSPACE }]);
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const forwarded = JSON.parse(String(init.body));
    expect(forwarded).toMatchObject({ request_id: REQUEST_ID, question: "比较两段渠道" });
    expect(forwarded).not.toHaveProperty("tenantId");
    expect(forwarded).not.toHaveProperty("workspaceId");
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("rejects unauthorized callers before any upstream request", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    await expect(
      handleAnalysisRunRoute({
        ...input({
          tenantId: TENANT,
          workspaceId: WORKSPACE,
          request_id: REQUEST_ID,
          question: "比较两段渠道",
          history: [],
          selection: { mode: "auto" },
        }),
        execute: executeFor({ scopes: [] }, true),
      }),
    ).rejects.toBeInstanceOf(ApplicationError);
    expect(fetchMock).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("returns the cancel acknowledgement status", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const fetchMock = vi.fn(async () =>
      Response.json({ run_id: RUN_ID, status: "accepted" }, { status: 202 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const response = await handleAnalysisRunRoute({
      ...input({ tenantId: TENANT, workspaceId: WORKSPACE }, [
        "analysis",
        "runs",
        RUN_ID,
        "cancel",
      ]),
    });
    expect(response?.status).toBe(202);
    expect(await response?.json()).toEqual({ run_id: RUN_ID, status: "accepted" });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({});
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });
});
