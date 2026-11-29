import { describe, expect, it } from "vitest";
import { relayReliabilityEvents } from "@/server/model-agent-client";
import { reliabilityRunRequest } from "@/contracts/models";

const callId = "6a1f8b1c-7f18-4b7e-9a2f-1f2b3c4d5e6f";
const encoder = new TextEncoder();

const report = {
  call_id: callId,
  scenario: "normal",
  simulation: true,
  status: "completed",
  started_at: "2026-11-29T12:00:00Z",
  duration_ms: 12,
  calls: [],
  capacity: {
    capacity: 2,
    max_inflight: 4,
    peak_active: 1,
    peak_inflight: 1,
    quarantined: 0,
    remaining: 2,
  },
  submitted_answers: [],
  note: "",
};

function upstream(frames: string[]): Response {
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        for (const frame of frames) controller.enqueue(encoder.encode(frame));
        controller.close();
      },
    }),
  );
}

function event(value: unknown): string {
  return "data: " + JSON.stringify(value) + "\n\n";
}

describe("BFF reliability stream relay", () => {
  it("forwards start, progress and final in order", async () => {
    const response = upstream([
      event({ type: "start", call_id: callId, scenario: "normal" }),
      event({
        type: "progress",
        call_id: callId,
        sequence: 1,
        kind: "call_started",
        label: "主生成",
        text: "",
      }),
      event({ type: "final", call_id: callId, report }),
    ]);
    const text = await new Response(relayReliabilityEvents(response, callId)).text();
    const frames = text
      .trim()
      .split("\n\n")
      .map((frame) => JSON.parse(frame.replace(/^data: /, "")));
    expect(frames).toHaveLength(3);
    expect(frames[0].type).toBe("start");
    expect(frames[1].sequence).toBe(1);
    expect(frames[2].type).toBe("final");
    expect(frames[2].report.simulation).toBe(true);
  });

  it("rejects a stream without a final report", async () => {
    const response = upstream([event({ type: "start", call_id: callId, scenario: "normal" })]);
    await expect(new Response(relayReliabilityEvents(response, callId)).text()).rejects.toThrow();
  });

  it("rejects an event after the final report", async () => {
    const response = upstream([
      event({ type: "start", call_id: callId, scenario: "normal" }),
      event({ type: "final", call_id: callId, report }),
      event({
        type: "progress",
        call_id: callId,
        sequence: 2,
        kind: "preview",
        label: "主生成",
        text: "x",
      }),
    ]);
    await expect(new Response(relayReliabilityEvents(response, callId)).text()).rejects.toThrow();
  });

  it("rejects a mismatched call id", async () => {
    const response = upstream([event({ type: "start", call_id: "other", scenario: "normal" })]);
    await expect(new Response(relayReliabilityEvents(response, callId)).text()).rejects.toThrow();
  });

  it("rejects an unknown scenario id before the request leaves the BFF", () => {
    expect(() =>
      reliabilityRunRequest.parse({ call_id: callId, scenario: "https://evil.example" }),
    ).toThrow();
    expect(reliabilityRunRequest.parse({ call_id: callId, scenario: "recover_429" })).toEqual({
      call_id: callId,
      scenario: "recover_429",
    });
  });
});
