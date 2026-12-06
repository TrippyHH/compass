import { afterEach, describe, expect, it, vi } from "vitest";
import {
  DEFAULT_RUNTIME_POLICY,
  readRuntimePolicy,
  runtimePolicyKey,
  writeRuntimePolicy,
} from "../src/features/runtime/runtime-policy";

function storage() {
  const values = new Map<string, string>();
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
  };
}

afterEach(() => vi.unstubAllGlobals());

describe("runtime policy", () => {
  it("uses defaults without a browser or saved policy", () => {
    expect(readRuntimePolicy("t", "w")).toEqual(DEFAULT_RUNTIME_POLICY);
    vi.stubGlobal("window", { localStorage: storage() });
    expect(readRuntimePolicy("t", "w")).toEqual(DEFAULT_RUNTIME_POLICY);
  });

  it("round-trips per tenant and workspace, including unlimited", () => {
    vi.stubGlobal("window", { localStorage: storage() });
    writeRuntimePolicy("t", "w", { max_steps: null, timeout_seconds: 90 });
    expect(readRuntimePolicy("t", "w")).toEqual({ max_steps: null, timeout_seconds: 90 });
    expect(readRuntimePolicy("t2", "w")).toEqual(DEFAULT_RUNTIME_POLICY);
    expect(runtimePolicyKey("t", "w")).not.toBe(runtimePolicyKey("t2", "w"));
  });
});
