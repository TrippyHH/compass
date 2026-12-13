import { afterEach, describe, expect, it, vi } from "vitest";
import { analysisRunStart } from "../src/contracts/analysis-run";
import { parseAnalysisCancelAck, parseRunPacket } from "../src/lib/analysis-run-contracts";
import { relayRunEventPackets, relayRunPackets } from "../src/server/analysis-agent-client";
import { isModelRoute } from "../src/server/http/model-routes";
import { handleAnalysisRunRoute } from "../src/server/http/analysis-run-handler";
import { ApplicationError } from "../src/server/platform/errors";
import {
  applyCancelAck,
  applyRunEvent,
  beginRun,
  elapsedSeconds,
  failRun,
  markStopping,
  runErrorText,
  runStatusLabel,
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
  it.each(["live", "replay"])(
    "stops %s before forwarding a frame after revocation",
    async (mode) => {
      const checkAccess = vi.fn().mockResolvedValueOnce(true).mockRejectedValue(new Error("撤权"));
      const source = upstream([frame(started) + frame(toolStarted)]);
      const stream =
        mode === "live"
          ? relayRunPackets(source, REQUEST_ID, checkAccess)
          : relayRunEventPackets(source, RUN_ID, 0, checkAccess);
      const reader = stream.getReader();
      expect(new TextDecoder().decode((await reader.read()).value)).toContain("run.started");
      await expect(reader.read()).rejects.toThrow();
      expect(checkAccess).toHaveBeenCalledTimes(2);
    },
  );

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

  it("relays cursor events without changing their durable sequence", async () => {
    const text = [toolStarted, toolFinished, finished]
      .map((item) => `id: ${item.seq}\n${frame(item)}`)
      .join("");
    const output = await new Response(relayRunEventPackets(upstream([text]), RUN_ID, 1)).text();
    expect(output).toContain("id: 2");
    expect(output).toContain("id: 4");
    expect(output).toContain('"seq":4');
  });

  it("rejects a gap in resumed event sequence", async () => {
    const stream = relayRunEventPackets(upstream([frame(toolFinished)]), RUN_ID, 1);
    await expect(new Response(stream).text()).rejects.toBeDefined();
  });

  it("relays the final answer after a historical approval wait", async () => {
    const waiting = packet(2, {
      type: "run.finished",
      result: {
        status: "waiting",
        run_id: RUN_ID,
        wait_id: "55555555-5555-4555-8555-555555555555",
        approval: {
          approval_id: "55555555-5555-4555-8555-555555555555",
          tool_name: "apply_budget",
          effect: "external_write",
          arguments_preview: "",
          reason: "等待审批",
          policy: "approval_required",
        },
        message: "等待审批",
      },
    });
    const resumed = { ...finished, seq: 3 };
    const output = await new Response(
      relayRunEventPackets(upstream([frame(waiting), frame(resumed)]), RUN_ID, 1),
    ).text();
    expect(output).toContain("id: 2");
    expect(output).toContain("id: 3");
  });

  it("changes to the final answer phase only on its structured event", () => {
    let state = beginRun(REQUEST_ID);
    const narration = packet(1, {
      type: "execution.node",
      id: "narration",
      kind: "narration",
      status: "completed",
      revision: 1,
      title: "过程说明",
      summary: "最终回答会在后续出现",
      started_at_ms: 1,
      depends_on: [],
      preview: "",
    });
    state = applyRunEvent(state, narration);
    expect(state.finalAnswerStarted).toBe(false);
    const phase = parseRunPacket(packet(2, { type: "finalAnswer.started" }));
    state = applyRunEvent(state, phase);
    expect(state.finalAnswerStarted).toBe(true);
    expect(state.finalAnswer).toBeNull();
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
  it("marks a tool approval wait without a budget proposal", () => {
    const waiting = packet(4, {
      type: "run.finished",
      result: {
        status: "waiting",
        run_id: RUN_ID,
        wait_id: "55555555-5555-4555-8555-555555555555",
        approval: {
          approval_id: "66666666-6666-4666-8666-666666666666",
          tool_name: "apply_budget",
          effect: "external_write",
          arguments_preview: '{"adjustmentCent":-5000}',
          reason: "该工具需要人工批准后才能执行。",
          policy: "approval_required",
        },
        message: "等待人工批准后执行",
      },
    });
    let state = beginRun(REQUEST_ID);
    state = applyRunEvent(state, started);
    state = applyRunEvent(state, waiting);
    expect(state.phase).toBe("waiting");
    expect(state.result?.status).toBe("waiting");
    expect(runStatusLabel(state.phase)).toBe("等待人工决策");
  });

  it("keeps registered artifacts on the completed result", () => {
    const artifactPacket = packet(4, {
      type: "run.finished",
      result: {
        status: "completed",
        final_answer: "图表已生成。",
        file: { status: "none" },
        artifacts: [
          {
            artifact_id: "77777777-7777-4777-8777-777777777777",
            name: "chart.png",
            media_type: "image/png",
            size: 68,
            sha256: "a".repeat(64),
            content_base64: "iVBORw0KGgo=",
          },
        ],
      },
    });
    let state = beginRun(REQUEST_ID);
    state = applyRunEvent(state, started);
    state = applyRunEvent(state, artifactPacket);
    expect(state.result?.status).toBe("completed");
    expect(state.result?.status === "completed" ? state.result.artifacts : []).toHaveLength(1);
  });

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

  function executeFor(spy: { scopes: unknown[]; routes?: unknown[] }, fail = false) {
    return (async (
      _token: string,
      _mode: string,
      work: (services: unknown) => Promise<unknown>,
    ) => {
      if (fail) throw new ApplicationError("forbidden", "当前账号无权发起分析。");
      const value = await work({
        models: {
          authorize: async (_token: string, route: { purpose: string }, scope: unknown) => {
            spy.scopes.push(scope);
            spy.routes?.push(route);
            return {
              actor_user_id: "actor",
              purpose: route.purpose,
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
    expect(spy.scopes).toEqual(Array(5).fill({ tenantId: TENANT, workspaceId: WORKSPACE }));
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const forwarded = JSON.parse(String(init.body));
    expect(forwarded).toMatchObject({ request_id: REQUEST_ID, question: "比较两段渠道" });
    expect(forwarded).not.toHaveProperty("tenantId");
    expect(forwarded).not.toHaveProperty("workspaceId");
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("forwards session list and detail with owner scope", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const fetchMock = vi.fn(async () => Response.json([]));
    vi.stubGlobal("fetch", fetchMock);
    const response = await handleAnalysisRunRoute({
      request: new Request(
        `http://127.0.0.1:3000/api/web/v1/analysis/sessions?tenantId=${TENANT}&workspaceId=${WORKSPACE}`,
      ),
      token: "session-token",
      method: "GET",
      path: ["analysis", "sessions"],
      body: undefined,
      execute: executeFor({ scopes: [] }),
    });
    expect(response?.status).toBe(200);
    expect(await response?.json()).toEqual([]);
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toContain("/v1/analysis/sessions");
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("rejects approval receipts for another wait or the opposite decision", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const receipt = { run_id: RUN_ID, wait_id: REQUEST_ID, status: "approved", message: "已批准" };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ ...receipt, wait_id: OTHER_RUN }))
      .mockResolvedValueOnce(Response.json({ ...receipt, status: "rejected" }))
      .mockResolvedValueOnce(Response.json(receipt));
    vi.stubGlobal("fetch", fetchMock);
    const options = {
      ...input({ decision: "approve", wait_id: REQUEST_ID }, [
        "analysis",
        "runs",
        RUN_ID,
        "decision",
      ]),
      request: new Request(
        `http://localhost/api/web/v1/analysis/runs/${RUN_ID}/decision?tenantId=${TENANT}&workspaceId=${WORKSPACE}`,
        { method: "POST" },
      ),
    };
    await expect(handleAnalysisRunRoute(options)).rejects.toMatchObject({ code: "unavailable" });
    await expect(handleAnalysisRunRoute(options)).rejects.toMatchObject({ code: "unavailable" });
    expect(await (await handleAnalysisRunRoute(options))?.json()).toEqual(receipt);
  });

  it("reads queued status under chat permission and rejects a different run", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const status = { run_id: RUN_ID, request_id: REQUEST_ID, status: "queued", result: null };
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(Response.json(status))
        .mockResolvedValueOnce(Response.json({ ...status, run_id: OTHER_RUN })),
    );
    const spy = { scopes: [], routes: [] };
    const options = {
      ...input(undefined, ["analysis", "runs", RUN_ID], "GET"),
      request: new Request(
        `http://localhost/api/web/v1/analysis/runs/${RUN_ID}?tenantId=${TENANT}&workspaceId=${WORKSPACE}`,
      ),
      execute: executeFor(spy),
    };
    const reply = await handleAnalysisRunRoute(options);
    expect(reply?.headers.get("cache-control")).toContain("no-store");
    expect(await reply?.json()).toEqual(status);
    expect(spy.routes).toEqual([{ kind: "tenant", purpose: "chat" }]);
    await expect(handleAnalysisRunRoute(options)).rejects.toMatchObject({ code: "unavailable" });
  });

  it("authorizes and proxies persisted run events from a requested cursor", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const frames = [toolFinished, finished]
      .map((item) => `id: ${item.seq}\n${JSON.stringify(item).replace(/^/, "data: ")}\n\n`)
      .join("");
    const fetchMock = vi.fn(
      async () => new Response(frames, { headers: { "content-type": "text/event-stream" } }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request(
      `http://127.0.0.1:3000/api/web/v1/analysis/runs/${RUN_ID}/events?tenantId=${TENANT}&workspaceId=${WORKSPACE}&after=2`,
    );
    const response = await handleAnalysisRunRoute({
      request,
      token: "session-token",
      method: "GET",
      path: ["analysis", "runs", RUN_ID, "events"],
      body: undefined,
      execute: executeFor({ scopes: [] }),
    });
    expect(response?.status).toBe(200);
    expect(response?.headers.get("cache-control")).toBe("private, no-store");
    const body = await response!.text();
    expect(body).toContain("id: 3");
    expect(body).toContain('"seq":4');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("after=2");
    expect(new Headers(init.headers).get("x-compass-context")).toBeTruthy();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("requests manage scope and rejects extra fields in a timeline response", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const upstream = {
      run_id: RUN_ID,
      request_id: REQUEST_ID,
      accepted_at: "2026-12-08T00:00:00Z",
      status: "running",
      next_cursor: 1,
      attempts: [],
      events: [],
    };
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(Response.json(upstream)));
    vi.stubGlobal("fetch", fetchMock);
    const spy: { scopes: unknown[]; routes: unknown[] } = { scopes: [], routes: [] };
    const request = new Request(
      `http://127.0.0.1:3000/api/web/v1/analysis/runs/${RUN_ID}/timeline?tenantId=${TENANT}&workspaceId=${WORKSPACE}&after=1`,
    );
    const query = {
      request,
      token: "session-token",
      method: "GET",
      path: ["analysis", "runs", RUN_ID, "timeline"],
      body: undefined,
      execute: executeFor(spy),
    };
    await expect(
      handleAnalysisRunRoute({ ...query, execute: executeFor(spy, true) }),
    ).rejects.toThrow();
    expect(fetchMock).not.toHaveBeenCalled();
    const response = await handleAnalysisRunRoute(query);
    expect(await response?.json()).toEqual(upstream);
    expect(spy.routes).toEqual([{ kind: "tenant", purpose: "manage" }]);
    expect(response?.headers.get("cache-control")).toBe("private, no-store");
    fetchMock.mockResolvedValueOnce(Response.json({ ...upstream, lease_token: "secret" }));
    await expect(handleAnalysisRunRoute(query)).rejects.toThrow("不符合契约");
  });

  it("only relays usage for the authorized workspace and bounded window", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const snapshot = {
      tenant_id: TENANT,
      workspace_id: WORKSPACE,
      window_start: "2026-12-07T00:00:00Z",
      sampled_at: "2026-12-08T00:00:00Z",
      queued: 1,
      occupied: 1,
      waiting: 0,
      tenant_queue_limit: 24,
      tenant_concurrent_limit: 2,
      first_claim_count: 1,
      first_claim_mean_wait_ms: 200,
      occupied_slot_seconds: 12,
      model_calls: 2,
      known_tokens: 1000,
      unknown_usage_calls: 1,
      estimated_cost_micros: null,
    };
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(Response.json(snapshot)));
    vi.stubGlobal("fetch", fetchMock);
    const spy: { scopes: unknown[]; routes: unknown[] } = { scopes: [], routes: [] };
    const query = {
      token: "session-token",
      method: "GET",
      path: ["analysis", "usage"],
      body: undefined,
      execute: executeFor(spy),
    };
    const base = `http://127.0.0.1:3000/api/web/v1/analysis/usage?tenantId=${TENANT}&workspaceId=${WORKSPACE}`;
    await expect(
      handleAnalysisRunRoute({ ...query, request: new Request(`${base}&hours=169`) }),
    ).rejects.toThrow();
    expect(fetchMock).not.toHaveBeenCalled();
    const request = new Request(`${base}&hours=24`);
    const response = await handleAnalysisRunRoute({ ...query, request });
    expect(await response?.json()).toEqual(snapshot);
    expect(spy.routes).toEqual([{ kind: "tenant", purpose: "manage" }]);
    fetchMock.mockResolvedValueOnce(Response.json({ ...snapshot, workspace_id: TENANT }));
    await expect(handleAnalysisRunRoute({ ...query, request })).rejects.toThrow("不符合契约");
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

  it("forwards the owner-scoped workflow list", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const fetchMock = vi.fn(async () => Response.json({ items: [], next_cursor: null }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await handleAnalysisRunRoute({
      request: new Request(
        `http://127.0.0.1:3000/api/web/v1/analysis/workflows?tenantId=${TENANT}&workspaceId=${WORKSPACE}&active_only=true`,
        { method: "GET" },
      ),
      token: "session-token",
      method: "GET",
      path: ["analysis", "workflows"],
      body: undefined,
      execute: executeFor({ scopes: [] }),
    });
    expect(response?.status).toBe(200);
    expect(await response?.json()).toEqual({ items: [], next_cursor: null });
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toContain("/v1/analysis/workflows");
    expect(url).toContain("active_only");
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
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

const PLAN = {
  version: 1,
  active_id: "T1",
  items: [
    { id: "T1", title: "查询渠道", status: "in_progress" as const, depends_on: [] },
    { id: "T2", title: "拆解商品", status: "pending" as const, depends_on: ["T1"] },
  ],
  total: 2,
  completed: 0,
};

const BUDGET = {
  steps_limit: 20,
  steps_used: 3,
  tool_calls_limit: 40,
  tool_calls_used: 2,
  tokens_limit: 160000,
  tokens_used: 900,
  cost_micros_limit: 500000,
  cost_micros_used: 0,
  unknown_usage_calls: 0,
};

describe("analysis autonomy events", () => {
  it("tracks plan, verification and budget snapshots", () => {
    let state = beginRun(REQUEST_ID, 1_000);
    state = applyRunEvent(state, started);
    expect(state.planMode).toBe("auto");
    state = applyRunEvent(
      state,
      packet(2, { type: "plan.updated", accepted: true, version: 1, plan: PLAN, message: "" }),
    );
    expect(state.plan?.version).toBe(1);
    expect(state.plan?.active_id).toBe("T1");
    state = applyRunEvent(
      state,
      packet(3, {
        type: "verification.finished",
        target: "conclusion",
        status: "failed",
        layer: "tool_result",
        reason: "金额不一致",
        reason_code: "claim_mismatch",
      }),
    );
    expect(state.verification?.layer).toBe("tool_result");
    expect(state.verification?.reasonCode).toBe("claim_mismatch");
    state = applyRunEvent(state, packet(4, { type: "budget.updated", budget: BUDGET }));
    expect(state.budget?.tool_calls_used).toBe(2);
  });

  it("keeps the plan, products and verified claims on success", () => {
    let state = beginRun(REQUEST_ID, 1_000);
    state = applyRunEvent(
      state,
      packet(2, {
        type: "run.finished",
        result: {
          status: "completed",
          final_answer: "POS 贡献最大",
          file: { status: "none" },
          plan: PLAN,
          budget: BUDGET,
          products: [
            {
              spu_code: "SPU3",
              name: "跑步鞋",
              channel_code: "POS",
              paid_cent: 100000,
              delta_cent: 511199,
            },
          ],
          verified: [{ kind: "total_amount", source_query_ids: ["c1"], detail: "合计 100000 分" }],
        },
      }),
    );
    expect(state.phase).toBe("completed");
    expect(state.plan?.total).toBe(2);
    expect(state.products[0].spu_code).toBe("SPU3");
    expect(state.verified).toHaveLength(1);
    expect(state.finishedAt).not.toBeNull();
    expect(elapsedSeconds(state)).toBeGreaterThanOrEqual(0);
  });

  it("treats handoff as a distinct terminal with verified steps", () => {
    let state = beginRun(REQUEST_ID);
    state = applyRunEvent(
      state,
      packet(2, {
        type: "run.finished",
        result: {
          status: "handoff",
          reason: "manual_review",
          message: "证据冲突需要人工核对。",
          verified_steps: [{ todo_id: "T1", title: "查询渠道", summary: "已完成并核验" }],
        },
      }),
    );
    expect(state.phase).toBe("handoff");
    expect(state.result?.status).toBe("handoff");
    expect(runErrorText(state.result)).toContain("人工");
  });

  it("relays new autonomy events in order", async () => {
    const output = await read(
      relayRunPackets(
        upstream([
          frame(started),
          frame(
            packet(2, {
              type: "plan.updated",
              accepted: true,
              version: 1,
              plan: PLAN,
              message: "计划已接受。",
            }),
          ),
          frame(
            packet(3, {
              type: "verification.finished",
              target: "step",
              status: "ok",
              layer: null,
              tool_call_id: "call-1",
              reason: "",
            }),
          ),
          frame(packet(4, { type: "budget.updated", budget: BUDGET })),
          frame(packet(5, finished.event)),
        ]),
        REQUEST_ID,
      ),
    );
    expect(output.map((item) => item.event.type)).toEqual([
      "run.started",
      "plan.updated",
      "verification.finished",
      "budget.updated",
      "run.finished",
    ]);
  });

  it("applies run constraints defaults and bounds", () => {
    const parsed = analysisRunStart.parse({
      tenantId: "11111111-1111-4111-8111-111111111111",
      workspaceId: "22222222-2222-4222-8222-222222222222",
      request_id: REQUEST_ID,
      question: "比较两周",
      history: [],
      selection: { mode: "auto" },
    });
    expect(parsed.constraints).toEqual({ plan: "auto", max_steps: 6, timeout_seconds: 180 });
    const unlimited = analysisRunStart.parse({
      tenantId: "11111111-1111-4111-8111-111111111111",
      workspaceId: "22222222-2222-4222-8222-222222222222",
      request_id: REQUEST_ID,
      question: "比较两周",
      history: [],
      selection: { mode: "auto" },
      constraints: { plan: "required", max_steps: null, timeout_seconds: null },
    });
    expect(unlimited.constraints.max_steps).toBeNull();
    expect(unlimited.constraints.timeout_seconds).toBeNull();
    const large = analysisRunStart.parse({
      tenantId: "11111111-1111-4111-8111-111111111111",
      workspaceId: "22222222-2222-4222-8222-222222222222",
      request_id: REQUEST_ID,
      question: "比较两周",
      history: [],
      selection: { mode: "auto" },
      constraints: { plan: "auto", max_steps: 500, timeout_seconds: 3600 },
    });
    expect(large.constraints.max_steps).toBe(500);
    expect(() =>
      analysisRunStart.parse({
        tenantId: "11111111-1111-4111-8111-111111111111",
        workspaceId: "22222222-2222-4222-8222-222222222222",
        request_id: REQUEST_ID,
        question: "比较两周",
        history: [],
        selection: { mode: "auto" },
        constraints: { plan: "required", max_steps: 0, timeout_seconds: 180 },
      }),
    ).toThrow();
  });

  it("reports budget exhaustion with a distinct message", () => {
    expect(
      runErrorText({ status: "failed", error_code: "token_budget_exhausted", message: "" }),
    ).toContain("Token");
    expect(
      runErrorText({ status: "failed", error_code: "evidence_conflict", message: "" }),
    ).toContain("请稍后重试");
  });
});

describe("analysis retail BFF routes", () => {
  const TENANT = "11111111-1111-4111-8111-111111111111";
  const WORKSPACE = "22222222-2222-4222-8222-222222222222";

  function execute(scope: { tenantId: string; workspaceId: string }) {
    return (async (
      _token: string,
      _mode: string,
      work: (services: unknown) => Promise<unknown>,
    ) => {
      const value = await work({
        models: {
          authorize: async () => ({
            actor_user_id: "actor",
            purpose: "chat",
            scope: { kind: "tenant", tenant_id: scope.tenantId, workspace_id: scope.workspaceId },
          }),
        },
      });
      return { value, viewRevision: "rev-1" };
    }) as never;
  }

  it("forwards run constraints without browser scope", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const fetchMock = vi.fn(
      async () => new Response("", { headers: { "content-type": "text/event-stream" } }),
    );
    vi.stubGlobal("fetch", fetchMock);
    await handleAnalysisRunRoute({
      request: new Request("http://127.0.0.1:3000/api/web/v1/analysis/runs", { method: "POST" }),
      token: "session-token",
      method: "POST",
      path: ["analysis", "runs"],
      body: {
        tenantId: TENANT,
        workspaceId: WORKSPACE,
        request_id: REQUEST_ID,
        question: "先列计划",
        history: [],
        selection: { mode: "auto" },
        constraints: { plan: "required", max_steps: 20, timeout_seconds: 90 },
      },
      execute: execute({ tenantId: TENANT, workspaceId: WORKSPACE }),
    });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const forwarded = JSON.parse(String(init.body));
    expect(forwarded.constraints).toEqual({ plan: "required", max_steps: 20, timeout_seconds: 90 });
    expect(forwarded).not.toHaveProperty("tenantId");
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("relays the authorized retail catalog and ad-hoc query", async () => {
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "service-token");
    const catalog = {
      schema_name: "core",
      release: "retail-dev-test",
      tables: [{ name: "channel", columns: [{ name: "channel_code", data_type: "varchar" }] }],
      truncated: false,
    };
    const rows = {
      columns: [{ name: "channel_code", data_type: "varchar" }],
      rows: [["POS"]],
      row_count: 1,
      truncated: false,
      duration_ms: 4,
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(Response.json(catalog))
      .mockResolvedValueOnce(Response.json(rows));
    vi.stubGlobal("fetch", fetchMock);
    const params = new URLSearchParams({ tenantId: TENANT, workspaceId: WORKSPACE });
    const catalogResponse = await handleAnalysisRunRoute({
      request: new Request(
        `http://127.0.0.1:3000/api/web/v1/analysis/retail/catalog?${params.toString()}`,
        { method: "GET" },
      ),
      token: "session-token",
      method: "GET",
      path: ["analysis", "retail", "catalog"],
      body: undefined,
      execute: execute({ tenantId: TENANT, workspaceId: WORKSPACE }),
    });
    expect(catalogResponse?.status).toBe(200);
    expect(catalogResponse?.headers.get("cache-control")).toBe("private, no-store");
    expect((await catalogResponse?.json()).tables[0].name).toBe("channel");

    const queryResponse = await handleAnalysisRunRoute({
      request: new Request("http://127.0.0.1:3000/api/web/v1/analysis/retail/query", {
        method: "POST",
      }),
      token: "session-token",
      method: "POST",
      path: ["analysis", "retail", "query"],
      body: { tenantId: TENANT, workspaceId: WORKSPACE, sql: "select 1" },
      execute: execute({ tenantId: TENANT, workspaceId: WORKSPACE }),
    });
    expect(queryResponse?.status).toBe(200);
    expect((await queryResponse?.json()).rows).toEqual([["POS"]]);
    const [url, init] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(url).toContain("/v1/analysis/retail/query");
    expect(JSON.parse(String(init.body))).toEqual({ sql: "select 1" });
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });
});

describe("hybrid workflow contracts and state", () => {
  it("accepts a showcase and defaults it to null", () => {
    const base = {
      tenantId: "11111111-1111-4111-8111-111111111111",
      workspaceId: "22222222-2222-4222-8222-222222222222",
      request_id: REQUEST_ID,
      question: "渠道诊断",
      history: [],
      selection: { mode: "auto" },
    };
    expect(analysisRunStart.parse(base).showcase).toBeNull();
    expect(analysisRunStart.parse({ ...base, showcase: "dynamic_workflow" }).showcase).toBe(
      "dynamic_workflow",
    );
    expect(() => analysisRunStart.parse({ ...base, showcase: "unknown" })).toThrow();
  });

  it("merges execution nodes by id and keeps a waiting terminal", () => {
    let state = beginRun(REQUEST_ID);
    state = applyRunEvent(state, started);
    state = applyRunEvent(
      state,
      packet(2, {
        type: "execution.node",
        id: "wf-1",
        revision: 1,
        kind: "workflow",
        status: "running",
        title: "渠道异动诊断",
        summary: "执行中",
        started_at_ms: 1,
        depends_on: [],
      }),
    );
    state = applyRunEvent(
      state,
      packet(3, {
        type: "execution.node",
        id: "wf-1",
        revision: 2,
        kind: "workflow",
        status: "completed",
        title: "渠道异动诊断",
        summary: "完成",
        started_at_ms: 1,
        ended_at_ms: 2,
        depends_on: [],
      }),
    );
    expect(state.execution).toHaveLength(1);
    expect(state.execution[0].status).toBe("completed");
    state = applyRunEvent(
      state,
      packet(4, {
        type: "run.finished",
        result: {
          status: "waiting",
          run_id: RUN_ID,
          wait_id: "55555555-5555-4555-8555-555555555555",
          proposal: {
            proposal_id: "66666666-6666-4666-8666-666666666666",
            revision: 1,
            title: "预算提案",
            activity: "课堂演示活动",
            adjustment_cent: -5000,
            max_adjustment_cent: 10000,
            baseline: { start: "2025-11-17", end: "2025-11-24" },
            current: { start: "2025-11-24", end: "2025-12-01" },
            channel_code: "POS",
            evidence_summary: "POS 下滑",
          },
          message: "等待人工决策",
        },
      }),
    );
    expect(state.phase).toBe("waiting");
    expect(runStatusLabel(state.phase)).toContain("人工");
    expect(runErrorText(state.result)).toBe("");
  });

  it("keeps the save offer and workflow on success", () => {
    let state = beginRun(REQUEST_ID);
    state = applyRunEvent(
      state,
      packet(2, {
        type: "run.finished",
        result: {
          status: "completed",
          final_answer: "报告",
          file: { status: "none" },
          workflow: { mode: "generated", name: "渠道异动诊断", definition_version: 1 },
          draft: {
            draft_id: "77777777-7777-4777-8777-777777777777",
            name: "渠道异动诊断",
            entry_contract: "channel_attribution@1",
          },
        },
      }),
    );
    expect(state.workflow?.mode).toBe("generated");
    expect(state.draft?.draft_id).toBe("77777777-7777-4777-8777-777777777777");
  });
});
