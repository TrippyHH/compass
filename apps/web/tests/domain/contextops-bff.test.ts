import { afterEach, beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  execute: vi.fn(),
  authorize: vi.fn(),
  fetch: vi.fn(),
  session: vi.fn(),
}));
vi.mock("server-only", () => ({}));
vi.mock("../../src/server/composition", () => ({ execute: mocks.execute }));
import { handleContextOps } from "../../src/server/http/contextops-handler";

const scope = {
  tenantId: "99500000-0000-4000-8000-000000000010",
  workspaceId: "99500000-0000-4000-8000-000000000020",
};
const query = new URLSearchParams(scope);
const call = (path: string, params = "") =>
  handleContextOps(
    new Request("http://localhost/api/web/v1/contextops/" + path + "?" + query + params, {
      headers: { "X-Compass-Context": "forged" },
    }),
    "session",
    path.split("/"),
  );

beforeEach(() => {
  vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "fixture");
  vi.stubGlobal("fetch", mocks.fetch);
  mocks.session.mockResolvedValue({ isPlatformAdmin: false });
  mocks.authorize.mockResolvedValue({ purpose: "chat" });
  mocks.execute.mockImplementation(async (_token, _mode, fn) => ({
    value: await fn({
      models: { authorize: mocks.authorize },
      queries: { session: mocks.session },
    }),
    viewRevision: "42",
  }));
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("成员观测每次重建身份，只向 Agent 转发查询条件", async () => {
  const rows = { runs: [], total: 0, next_cursor: null };
  mocks.fetch.mockResolvedValueOnce(Response.json(rows));
  const res = await call("runs", "&window=7d");
  expect(await res.json()).toEqual(rows);
  expect(res.headers.get("cache-control")).toContain("no-store");
  expect(res.headers.get("x-compass-view-revision")).toBe("42");
  expect(mocks.authorize).toHaveBeenCalledWith("session", {
    ...scope,
    kind: "tenant",
    purpose: "chat",
  });
  const [url, init] = mocks.fetch.mock.calls[0];
  expect(url.pathname + url.search).toBe("/v1/contextops/runs?window=7d");
  expect(init.headers["X-Compass-Context"]).not.toBe("forged");
});
it("禁止成员查看全局安全记录，拒绝重复参数和未登记路径", async () => {
  await expect(call("security/events")).rejects.toMatchObject({ code: "forbidden" });
  await expect(call("runs", "&tenantId=" + scope.tenantId)).rejects.toMatchObject({
    code: "validation_failed",
  });
  await expect(call("runs/../models")).rejects.toMatchObject({ code: "not_found" });
  expect(mocks.fetch).not.toHaveBeenCalled();
});
it("平台权限携带工作区，Agent 响应包含额外正文时拒绝转发", async () => {
  mocks.session.mockResolvedValueOnce({ isPlatformAdmin: true });
  mocks.fetch.mockResolvedValueOnce(
    Response.json({ events: [], next_cursor: null, body: "private" }),
  );
  await expect(call("security/events")).rejects.toMatchObject({ code: "unavailable" });
  expect(mocks.authorize).toHaveBeenCalledWith("session", {
    ...scope,
    kind: "tenant",
    purpose: "contextops_admin",
  });
});
