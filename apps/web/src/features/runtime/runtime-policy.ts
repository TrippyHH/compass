"use client";

export type RuntimePolicy = {
  max_steps: number | null;
  timeout_seconds: number | null;
};

export const DEFAULT_RUNTIME_POLICY: RuntimePolicy = {
  max_steps: 6,
  timeout_seconds: 180,
};

const KEY_PREFIX = "compass.runtime-policy";

export function runtimePolicyKey(tenantId?: string | null, workspaceId?: string | null): string {
  return `${KEY_PREFIX}:${tenantId ?? "none"}:${workspaceId ?? "none"}`;
}

export function readRuntimePolicy(
  tenantId?: string | null,
  workspaceId?: string | null,
): RuntimePolicy {
  if (typeof window === "undefined") return DEFAULT_RUNTIME_POLICY;
  try {
    const raw = window.localStorage.getItem(runtimePolicyKey(tenantId, workspaceId));
    if (!raw) return DEFAULT_RUNTIME_POLICY;
    const value = JSON.parse(raw) as Partial<RuntimePolicy>;
    return {
      max_steps:
        value.max_steps === null
          ? null
          : typeof value.max_steps === "number" && value.max_steps > 0
            ? Math.floor(value.max_steps)
            : DEFAULT_RUNTIME_POLICY.max_steps,
      timeout_seconds:
        value.timeout_seconds === null
          ? null
          : typeof value.timeout_seconds === "number" && value.timeout_seconds > 0
            ? Math.floor(value.timeout_seconds)
            : DEFAULT_RUNTIME_POLICY.timeout_seconds,
    };
  } catch {
    return DEFAULT_RUNTIME_POLICY;
  }
}

export function writeRuntimePolicy(
  tenantId: string | null | undefined,
  workspaceId: string | null | undefined,
  policy: RuntimePolicy,
): void {
  window.localStorage.setItem(runtimePolicyKey(tenantId, workspaceId), JSON.stringify(policy));
}
