import { describe, expect, it } from "vitest";
import { observationHeaders, readObservationHeaders } from "@/server/model-agent-client";
import { langfuseProjectUrl } from "@/server/platform/observability";
import { comparisonQuery } from "@/contracts/models";
import { parseModelComparison, parseObservabilityStatus } from "@/lib/model-contracts";

const traceId = "4bf92f3577b34da6a3ce929d0e0e4736";

function response(headers: Record<string, string>): Response {
  return new Response("{}", { headers });
}

const status = {
  enabled: true,
  configured: true,
  mode: "metadata",
  environment: "local",
  instance_id: "agent-1",
  service_name: "compass-agent",
  service_version: "0.1.0",
  sample_ratio: 1,
  queue_depth: 3,
  queue_capacity: 512,
  dropped_spans: 0,
  export_errors: 0,
  last_export: "success",
};

const comparison = {
  window: "24h",
  environment: "local",
  from_timestamp: "2026-12-01T00:00:00Z",
  to_timestamp: "2026-12-02T00:00:00Z",
  sample_ratio: 1,
  data_state: "partial",
  rows: [
    {
      provider_id: "6a1f8b1c-7f18-4b7e-9a2f-1f2b3c4d5e6f",
      model: "deepseek-flash",
      logical_count: 10,
      completed: 6,
      failed: 2,
      canceled: 1,
      incomplete: 1,
      success_rate: 0.6,
      mean_duration_ms: 1000,
      attempt_count: 8,
      known_input_tokens: 100,
      known_output_tokens: 20,
      unknown_usage_attempts: 1,
      known_estimated_usd: 0.01,
      unknown_cost_attempts: 2,
      data_state: "partial",
    },
  ],
};

describe("observation response headers", () => {
  it("passes only a lowercase 32-character trace id and a 0/1 flag", () => {
    expect(
      readObservationHeaders(
        response({ "X-Compass-Trace-Id": traceId, "X-Compass-Trace-Sampled": "1" }),
      ),
    ).toEqual({
      traceId,
      sampled: true,
    });
    expect(
      readObservationHeaders(
        response({ "X-Compass-Trace-Id": traceId, "X-Compass-Trace-Sampled": "0" }),
      ),
    ).toEqual({
      traceId,
      sampled: false,
    });
    expect(
      readObservationHeaders(response({ "X-Compass-Trace-Id": traceId.toUpperCase() })),
    ).toEqual({
      traceId: null,
      sampled: null,
    });
    expect(
      readObservationHeaders(
        response({ "X-Compass-Trace-Id": "short", "X-Compass-Trace-Sampled": "maybe" }),
      ),
    ).toEqual({
      traceId: null,
      sampled: null,
    });
  });

  it("maps valid observation headers and omits unknown values", () => {
    expect(observationHeaders({ traceId, sampled: false })).toEqual({
      "X-Compass-Trace-Id": traceId,
      "X-Compass-Trace-Sampled": "0",
    });
    expect(observationHeaders({ traceId: null, sampled: null })).toEqual({});
  });
});

describe("observation DTO contracts", () => {
  it("accepts a safe status and rejects negative counters", () => {
    expect(parseObservabilityStatus(status).mode).toBe("metadata");
    expect(() => parseObservabilityStatus({ ...status, dropped_spans: -1 })).toThrow();
    expect(() => parseObservabilityStatus({ ...status, mode: "unknown" })).toThrow();
  });

  it("accepts a fixed comparison and rejects an unknown window", () => {
    expect(parseModelComparison(comparison).rows[0].success_rate).toBe(0.6);
    expect(() => parseModelComparison({ ...comparison, window: "30d" })).toThrow();
    expect(() =>
      parseModelComparison({
        ...comparison,
        rows: [{ ...comparison.rows[0], data_state: "partial_unknown" }],
      }),
    ).toThrow();
  });
});

describe("fixed comparison query", () => {
  it("requires two distinct UUIDs and a supported window", () => {
    const a = "6a1f8b1c-7f18-4b7e-9a2f-1f2b3c4d5e6f";
    const b = "6a1f8b1c-7f18-4b7e-9a2f-1f2b3c4d5e70";
    expect(comparisonQuery.parse({ provider_a: a, provider_b: b })).toEqual({
      provider_a: a,
      provider_b: b,
      window: "24h",
    });
    expect(() => comparisonQuery.parse({ provider_a: a, provider_b: a })).toThrow();
    expect(() => comparisonQuery.parse({ provider_a: a, provider_b: b, window: "30d" })).toThrow();
    expect(() => comparisonQuery.parse({ provider_a: a, provider_b: b, query: "{}" })).toThrow();
  });
});

describe("fixed Langfuse entry", () => {
  it("accepts only an http(s) project URL without credentials or query", () => {
    expect(langfuseProjectUrl(undefined)).toBeNull();
    expect(langfuseProjectUrl("")).toBeNull();
    expect(langfuseProjectUrl("http://127.0.0.1:8104/project/abc")).toBe(
      "http://127.0.0.1:8104/project/abc",
    );
    expect(langfuseProjectUrl("https://langfuse.example.com/project/abc")).toBe(
      "https://langfuse.example.com/project/abc",
    );
    expect(langfuseProjectUrl("http://langfuse.example.com/project/abc")).toBeNull();
    expect(langfuseProjectUrl("https://user:pass@langfuse.example.com/project/abc")).toBeNull();
    expect(langfuseProjectUrl("https://langfuse.example.com/project/abc?x=1")).toBeNull();
    expect(langfuseProjectUrl("https://langfuse.example.com/")).toBeNull();
    expect(langfuseProjectUrl("not a url")).toBeNull();
  });
});
