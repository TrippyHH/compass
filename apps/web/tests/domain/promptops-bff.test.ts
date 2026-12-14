import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  execute: vi.fn(),
  authorize: vi.fn(),
  fetch: vi.fn(),
}));

vi.mock("server-only", () => ({}));
vi.mock("../../src/server/composition", () => ({
  execute: mocks.execute,
}));

import { ApiError } from "../../src/client/request-scope";
import { isModelContract } from "../../src/contracts/model-contract";
import { matchPage } from "../../src/lib/page-catalog";
import { handlePromptOpsRequest, isPromptOpsRoute } from "../../src/server/http/promptops-handler";
import { csrfToken } from "../../src/server/http/security";
import { ApplicationError } from "../../src/server/platform/errors";

const ORIGIN = "http://127.0.0.1:8100";
const SESSION_TOKEN = "a".repeat(43);

describe("PromptOps BFF 路由优先级、鉴权前置、大小上限与错误白名单", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("WEB_PUBLIC_ORIGIN", ORIGIN);
    vi.stubEnv("WEB_AUTH_ALLOW_LOCAL_HTTP", "true");
    vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "internal-test-service-token");
    vi.stubEnv("AGENT_API_URL", "http://agent.test");
    vi.stubGlobal("fetch", mocks.fetch);
    mocks.authorize.mockResolvedValue({
      actor_user_id: "99300000-0000-4000-8000-000000000001",
      scope: { kind: "platform" },
      purpose: "promptops_manage",
    });
    mocks.execute.mockImplementation(async (_token, _mode, work) => {
      const value = await work({ models: { authorize: mocks.authorize } });
      return { value, viewRevision: "a".repeat(64) };
    });
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("精确识别启动卡片与管理端路径，先于 analysis/models 通配分支", () => {
    expect(isPromptOpsRoute("analysis/prompt-starters")).toBe(true);
    expect(isPromptOpsRoute("platform/models/prompt-starters")).toBe(true);
    expect(isPromptOpsRoute("platform/promptops/tree")).toBe(true);
    expect(isPromptOpsRoute("platform/promptops/releases")).toBe(true);
    expect(isPromptOpsRoute("analysis/sessions")).toBe(false);
    expect(isPromptOpsRoute("platform/models/providers")).toBe(false);
  });

  it("在平台管理目录中正确注册 /platform/promptops 页面", () => {
    const matched = matchPage("/platform/promptops");
    expect(matched?.page.id).toBe("platform-promptops");
    expect(matched?.page.scopeKind).toBe("platform");
    expect(matched?.page.kind).toBe("implemented");
  });

  it("生成契约校验覆盖 DashboardDocumentV1 与 PromptStarterCards", () => {
    expect(
      isModelContract("DashboardDocumentV1", {
        schemaVersion: "1",
        title: "POS 渠道概览",
        scopeLabel: "源山总部",
        asOf: "2025-11-23",
        widgets: [{ id: "w1", kind: "metric", title: "实付金额", value: 14108.89, unit: "元" }],
      }),
    ).toBe(true);

    expect(
      isModelContract("DashboardDocumentV1", {
        schemaVersion: "2",
        title: "非法版本",
        scopeLabel: "x",
        asOf: "x",
        widgets: [],
      }),
    ).toBe(false);

    expect(
      isModelContract("PromptStarterCards", {
        purpose: "chat",
        generation: 1,
        cards: [{ id: "c1", title: "核对实付", text: "请核对本周 POS 实付" }],
      }),
    ).toBe(true);
  });

  it("缺少有效 CSRF 令牌时在解析请求体前即返回 403", async () => {
    const req = new Request(`${ORIGIN}/api/web/v1/platform/promptops/file-draft`, {
      method: "POST",
      headers: {
        Origin: ORIGIN,
        "Content-Type": "application/json",
      },
      body: "{not-json",
    });
    const res = await handlePromptOpsRequest(req, SESSION_TOKEN);
    expect(res.status).toBe(403);
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    expect(mocks.execute).not.toHaveBeenCalled();
  });

  it("非平台管理员携带非法请求体访问时，先完成鉴权返回 403 而非 422 泄露结构", async () => {
    mocks.authorize.mockRejectedValueOnce(
      new ApplicationError("forbidden", "仅平台管理员可访问。"),
    );
    const req = new Request(`${ORIGIN}/api/web/v1/platform/promptops/file-draft`, {
      method: "POST",
      headers: {
        Origin: ORIGIN,
        "X-CSRF-Token": csrfToken(SESSION_TOKEN),
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ unexpected: true }),
    });
    const res = await handlePromptOpsRequest(req, SESSION_TOKEN);
    expect(res.status).toBe(403);
    expect(mocks.fetch).not.toHaveBeenCalled();
  });

  it("单文件正文超过 256 KiB UTF-8 字节上限时明确返回 413 prompt_too_large", async () => {
    const req = new Request(`${ORIGIN}/api/web/v1/platform/promptops/file-draft`, {
      method: "POST",
      headers: {
        Origin: ORIGIN,
        "X-CSRF-Token": csrfToken(SESSION_TOKEN),
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        path: "tasks/business_qa/system.md",
        body: "a".repeat(256 * 1024 + 1),
        expectedEditRev: 1,
        baseEpoch: 1,
        requestId: "99300000-0000-4000-8000-000000000009",
      }),
    });
    const res = await handlePromptOpsRequest(req, SESSION_TOKEN);
    expect(res.status).toBe(413);
    const data = (await res.json()) as { error: { code: string } };
    expect(data.error.code).toBe("prompt_too_large");
    expect(mocks.fetch).not.toHaveBeenCalled();
  });

  it("领域错误透传白名单过滤未登记错误码与未登记内部 detail 字段", async () => {
    // 1. 已登记 409 version_conflict 保留白名单冲突字段，剔除未登记内部字段
    mocks.fetch.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: {
            code: "version_conflict",
            message: "raw",
            currentVersion: 4,
            detail: { path: "tasks/business_qa/system.md", actualEditRev: 4, secretInternal: "x" },
          },
        }),
        { status: 409, headers: { "Content-Type": "application/json" } },
      ),
    );
    const r409 = await handlePromptOpsRequest(
      new Request(`${ORIGIN}/api/web/v1/platform/promptops/tree`, { method: "GET" }),
      SESSION_TOKEN,
    );
    expect(r409.status).toBe(409);
    const d409 = (await r409.json()) as {
      error: { code: string; detail?: Record<string, unknown> };
    };
    expect(d409.error.code).toBe("version_conflict");
    expect(d409.error.detail).toEqual({ path: "tasks/business_qa/system.md", actualEditRev: 4 });

    // 2. 未登记错误码必须降级为 503 unavailable
    mocks.fetch.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ error: { code: "unregistered_internal_leak", message: "stack trace" } }),
        { status: 409, headers: { "Content-Type": "application/json" } },
      ),
    );
    const r503 = await handlePromptOpsRequest(
      new Request(`${ORIGIN}/api/web/v1/platform/promptops/tree`, { method: "GET" }),
      SESSION_TOKEN,
    );
    expect(r503.status).toBe(503);
  });

  it("ApiError 保留受控结构化冲突 detail 字段供前端 409 冲突展示", () => {
    const err = new ApiError(409, "版本冲突", "version_conflict", 3, {
      path: "tasks/business_qa/system.md",
      expectedEditRev: 2,
      actualEditRev: 3,
    });
    expect(err.status).toBe(409);
    expect(err.code).toBe("version_conflict");
    expect(err.currentVersion).toBe(3);
    expect(err.detail?.actualEditRev).toBe(3);
  });
});
