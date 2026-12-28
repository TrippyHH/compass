import { expect, test, type Locator, type Page } from "@playwright/test";
import { DurableAnalysisFixture, fixtureProviderId } from "./durable-analysis.fixture";

const id = (n: number) => `99500000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const tenantId = id(10);
const workspaceId = id(20);
const workspace = `/t/${tenantId}/w/${workspaceId}`;
const server = "零售排期";
const remote = "get_promotion_schedule";
const label = `${server}/${remote}`;
const internalName = "mcp_40904424e3934afc83167ff5ddb64840_68ac6299b64a00bb12551fdc";
const digest = "3181ce47d510d65a71b15c33d7bf4f1d4fd68328b310c182d5f6c3108d78cf26";
const endpoint = "https://retail.example.invalid/mcp";
const cloud = "云端资料库";
const cloudUrl = "https://cloud.example.invalid/mcp";
const tools = [
  { name: remote, description: "查询大促排期", declarationBytes: 1088 },
  { name: "get_competitor_prices", description: "查询竞品价格", declarationBytes: 880 },
];
const passed = {
  passed: true,
  probeStatus: "passed",
  elapsedMs: 42,
  tools,
  errors: [],
  warnings: [],
};
const failed = {
  passed: false,
  probeStatus: "failed",
  elapsedMs: 8,
  tools: [],
  errors: ["握手探测失败"],
  warnings: [],
};
const warning = "远端工具清单已变更，请点击编辑重新探测并复核机审。";
const personal = {
  id: id(287),
  name: server,
  source: "custom",
  catalogItemId: null,
  endpoint,
  authType: "bearer",
  hasToken: true,
  revision: 1,
  loadingMode: "deferred",
  enabled: true,
  required: false,
  maxInflight: 1,
  available: true,
  checkStatus: "passed",
  selectedTools: [remote],
  toolPolicies: [{ name: remote, effect: "read_only", approval: "none" }],
  lastCheck: passed,
  lastSyncWarning: null,
};
const preset = {
  id: id(288),
  name: cloud,
  endpoint: cloudUrl,
  slug: "cloud_docs",
  summary: "检索云端经营资料",
  source: "builtin_preset",
  assetType: "mcp_remote",
  visibility: "platform_public",
  authType: "none",
  status: "published",
  revision: 1,
  discoveredTools: tools,
  lastCheck: passed,
  reviewComment: null,
  canEdit: false,
  canReview: false,
  connectionId: null,
};
const submitted = {
  ...preset,
  id: id(289),
  name: server,
  endpoint,
  slug: "retail_schedule",
  summary: "查询内部大促排期",
  source: "submitted",
  visibility: "tenant_private",
  authType: "bearer",
  canReview: true,
};

// 使用专用教学库完成登录和鉴权。插件、观测与对话回执限定在每个浏览器上下文。
async function login(page: Page, pageId: string, actor: "admin" | "analyst" = "admin") {
  const origin = `http://127.0.0.1:${process.env.WEB_TEST_PORT ?? 8110}`;
  const response = await page.request.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: { loginName: `teaching.${actor}`, password: process.env.WEB_TEST_PASSWORD },
  });
  expect(response.status()).toBe(200);
  const scope = new URLSearchParams({ pageId, tenantId, workspaceId });
  const session = await page.request.get(`/api/web/v1/session?${scope}`);
  expect(session.status()).toBe(200);
  const revision = session.headers()["x-compass-view-revision"];
  expect(revision).toBeTruthy();
  const headers = { "X-Compass-View-Revision": revision, "Cache-Control": "no-store" };
  const get = (path: string, json: unknown) =>
    page.route(`**/api/${path}?**`, (route) => route.fulfill({ headers, json }));
  return { headers, get, revision };
}

// 必须按 Tab 真正到达目标，避免用 focus() 跳过焦点陷阱和被移出 Tab 顺序的控件。
async function reach(target: Locator) {
  await expect(target).toBeVisible();
  await expect(target).toBeEnabled();
  for (let i = 0; i < 60; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await target.page().keyboard.press("Tab");
  }
  await expect(target).toBeFocused();
}

async function activate(target: Locator, key = "Enter") {
  await reach(target);
  await target.page().keyboard.press(key);
}

async function typeInto(target: Locator, text: string) {
  await reach(target);
  const keyboard = target.page().keyboard;
  await keyboard.press("ControlOrMeta+a");
  await keyboard.insertText(text);
  await expect(target).toHaveValue(text);
}

async function cancel(opener: Locator) {
  const page = opener.page();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
  await expect(opener).toBeFocused();
}

function button(root: Page | Locator, name: string | RegExp) {
  return root.getByRole("button", { name, exact: typeof name === "string" });
}

async function plugins(page: Page, actor: "admin" | "analyst" = "admin") {
  const { headers } = await login(page, "plugins-all", actor);
  // 每一步显式给出回执和下一次刷新数据，独立验证 UI 发出的动作、版本与个人工具选择。
  const data = {
    marketplace: {
      items: [
        preset,
        submitted,
        { ...submitted, id: id(290), name: "门店库存", slug: "retail_stock" },
      ],
    },
    connections: { items: [] as object[], enabledCount: 0, toolCount: 0, savedPct: 0 },
    catalog: { items: [] as object[] },
  };
  const replies: { request: string; body: Record<string, unknown>; response: object | null }[] = [];
  await page.route("**/api/web/v1/plugins/**", (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.slice("/api/web/v1/plugins/".length);
    if (req.method() === "GET") {
      expect(Object.hasOwn(data, path)).toBeTruthy();
      return route.fulfill({ headers, json: data[path as keyof typeof data] });
    }
    const reply = replies.shift();
    if (!reply) throw new Error("未预期的插件请求 " + req.method() + " " + path);
    expect(req.method() + " " + path).toBe(reply.request);
    expect(Boolean(req.headers()["x-csrf-token"])).toBe(true);
    const body = req.postDataJSON();
    expect(body).toMatchObject(reply.body);
    if (!("token" in reply.body)) expect(body.token ?? "").toBe("");
    return reply.response === null
      ? route.fulfill({ headers, status: 204 })
      : route.fulfill({ headers, json: reply.response });
  });
  const dialog = page.getByRole("dialog");
  const tab = (name: string) => page.getByRole("tab", { name: new RegExp(name) });
  const row = (name: string) => page.getByRole("row").filter({ hasText: name });
  const open = async () => {
    await page.goto(workspace + "/plugins");
    await expect(page.getByRole("heading", { level: 1, name: "全部插件" })).toBeVisible();
    await expect(tab("插件市场")).toHaveAttribute("aria-selected", "true");
  };
  const send = async (
    target: Locator,
    request: string,
    body: Record<string, unknown>,
    response: object | null,
    key = "Enter",
  ) => {
    replies.push({ request, body, response });
    await activate(target, key);
    await expect.poll(() => replies.length).toBe(0);
  };
  return { data, dialog, tab, row, open, send };
}

async function capture(name: string, target: Locator) {
  const page = target.page();
  await expect(target).toBeVisible();
  await target.scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath(name + ".png"), animations: "disabled" });
  // 表格允许在自己的容器中滚动，也要核对页面和当前操作目标没有被裁切。
  const box = await target.evaluate((el) => {
    const { left, right } = el.getBoundingClientRect();
    const root = document.documentElement;
    return { left, right, screen: window.innerWidth, width: root.scrollWidth };
  });
  expect(box.width).toBeLessThanOrEqual(box.screen);
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(box.screen + 1);
}

async function contextOps(page: Page) {
  const { get } = await login(page, "my-contextops");
  const run = {
    run_id: id(281),
    actor_id: id(2),
    session_id: id(282),
    session_title: "复核大促排期",
    created_at: "2026-12-01T01:00:00Z",
    status: "completed",
    scene_id: "SC-03",
    policy_digest: "test-policy",
    step_count: 2,
    duration_ms: 220,
    tokens: 5000,
    compressed: false,
    drop_rate: null,
    blocked: 0,
    trace_id: null,
    failures: [],
    outcome: "text",
  };
  await get("web/v1/contextops/overview", {
    run_count: 9,
    session_count: 8,
    actors: [],
    policies: [],
    scenes: [run.scene_id],
    duration: null,
    avg_turns: 2,
    min_turns: 2,
    max_turns: 2,
    avg_search_turns: 1,
    drop_rate: null,
    compressed_success: null,
    uncompressed_success: null,
    failures: {},
    security: {},
    source_tokens: {},
    preparation_ratio: null,
    terminal_outcome_counts: { text: 9 },
    turn_completion_breakdown: { completed: 9 },
    tool_search_run_count: 7,
    tool_search_call_count: 12,
    tool_search_hit_rate: 0.75,
    tool_search_saving_rate: 0.68,
  });
  await get("web/v1/contextops/runs", { runs: [run], total: 1, next_cursor: null });
  await get(`web/v1/contextops/runs/${run.run_id}/flow`, {
    run,
    langfuse_url: null,
    nodes: [
      {
        track: "input",
        phase: "work",
        step_id: id(283),
        turn: 2,
        label: "检索后装配",
        stage: "compile",
        status: "compiled",
        duration_ms: 50,
        start_ms: 50,
        blocked: 0,
        redacted: 0,
        tokens: 5000,
        decisions: [],
        funnel: {},
        sources: {},
        prompt_generation: 1,
        semantic_version: null,
        snapshot_ref: null,
        toolAssembly: {
          authorized_count: 5,
          exposed_count: 2,
          deferred_count: 3,
          excluded_count: 0,
          permission_filtered_count: 0,
          declaration_tokens: 300,
          declaration_bytes: 1200,
          exposed: [
            { name: "tool_search", label: "tool_search", channel: "always_on", pack: "core" },
            { name: internalName, label, channel: "tool_search_activated", pack: "mcp" },
          ],
          deferred: ["零售排期/prices", "零售排期/calendar", "零售排期/stock"],
          excluded: [],
          tool_search_active: true,
          tool_search_mode: "auto",
          deferred_universe_count: 4,
          activated_deferred_count: 1,
          full_declaration_tokens: 1000,
          saved_declaration_tokens: 700,
          token_saving_ratio: 0.7,
          prefix_digest: digest,
        },
      },
    ],
  });
  await page.goto(workspace + "/analysis/contextops");
}

async function timeline(page: Page) {
  const { get, revision } = await login(page, "analysis-new");
  const model = new DurableAnalysisFixture(page, revision);
  await model.install();
  const supported = { state: "supported", reason: "UI fixture" };
  await get("web/v1/models/available", {
    items: [
      {
        id: fixtureProviderId,
        alias: "测试模型",
        api_model: "ui-fixture",
        kind: "llm",
        capabilities: {
          sync: supported,
          stream: supported,
          tools: supported,
          thinking: supported,
          json_output: supported,
          schema_output: supported,
          reasoning_efforts: ["low"],
        },
      },
    ],
  });
  await get("web/v1/analysis/prompt-starters", {
    generation: 1,
    default_choice: null,
    tool_description: null,
  });
  await get("mcp/connections", { items: [] });
  await page.goto(workspace + "/analysis");
  await expect(page.getByLabel("选择 Chat 主模型")).toBeEnabled();
  model.holdNext();
  const input = page.getByLabel("分析问题");
  await input.fill("帮我复核大促排期");
  await input.press("Enter");
  await expect.poll(() => model.runs.size).toBe(1);
  expect(model.requests[0].constraints?.toolSelection?.mcpServerIds ?? []).toEqual([]);
  model.publishExecution({
    id: id(284),
    revision: 1,
    kind: "tool",
    status: "completed",
    title: "检索按需工具",
    summary: `大促 排期 · BM25 · ${label} · 3 ms`,
    origin: { kind: "builtin", toolName: "tool_search" },
    startedAtMs: 100,
    endedAtMs: 103,
    display: { policy: "summary" },
  });
  model.publishExecution({
    id: id(285),
    revision: 1,
    kind: "tool",
    status: "completed",
    title: internalName,
    origin: { kind: "mcp", serverId: id(286), serverName: server, toolName: remote },
    startedAtMs: 150,
    endedAtMs: 200,
    display: { policy: "summary" },
  });
  model.release();
}

for (const width of [1440, 390]) {
  test.describe(`插件市场 · ${width}px`, () => {
    test.use({ viewport: { width, height: 844 } });

    test("AC-01/04/06 市场、个人接入、质检和审核均可键盘操作", async ({ page }) => {
      const { data, open, tab, dialog, row, send } = await plugins(page);
      data.connections = { items: [personal], enabledCount: 1, toolCount: 1, savedPct: 85 };
      data.catalog.items = [{ ...submitted, status: "pending_review" }];
      await open();
      const card = page.getByRole("article").filter({ hasText: cloud });
      await capture("market", card);
      const preview = button(card, "查看工具");
      await activate(preview);
      await expect(dialog).toContainText(remote);
      await cancel(preview);
      await activate(button(card, "接入"));
      await expect(dialog.getByLabel("加载模式")).toHaveValue("deferred");
      await send(
        button(dialog, "保存接入"),
        "POST connections",
        { catalogItemId: preset.id, loadingMode: "deferred", enabled: true },
        { ...personal, name: cloud },
      );
      await expect(tab("我的插件")).toHaveAttribute("aria-selected", "true");
      const own = row(server);
      await capture("mine", button(own, "编辑"));
      await send(
        button(own, "测试"),
        "POST connections/probe",
        { connectionId: personal.id },
        failed,
      );
      await expect(page.getByRole("status").first()).toContainText("握手探测失败");
      const edit = button(own, "编辑");
      await activate(edit);
      const token = dialog.getByPlaceholder("已加密保存，留空保持当前凭据不变");
      await expect(token).toHaveValue("");
      await capture("edit", token);
      await cancel(edit);
      await activate(button(own, "提交上架"));
      await expect(dialog.getByLabel("Endpoint")).toHaveValue(endpoint);
      await send(
        button(dialog, "保存草稿"),
        "POST catalog",
        { connectionId: personal.id, authType: "bearer", endpoint },
        submitted,
      );
      await activate(tab("我的插件"));
      await page.keyboard.press("ArrowRight");
      await expect(tab("上架审核")).toHaveAttribute("aria-selected", "true");
      await activate(button(page, "批准"));
      await capture("review", dialog.getByLabel("审核意见"));
      await typeInto(dialog.getByLabel("审核意见"), "已核对");
      await send(
        button(dialog, "批准"),
        "POST catalog/" + submitted.id + "/review",
        { action: "approve", revision: 1, comment: "已核对" },
        submitted,
      );
    });
    test("AC-04 分析师私人接入和下架权限", async ({ page }) => {
      const { data, open, tab, dialog, row, send } = await plugins(page, "analyst");
      await open();
      await expect(tab("上架审核")).toHaveCount(0);
      await activate(button(page, "自定义 MCP 接入"));
      await typeInto(dialog.getByLabel("插件名称"), server);
      await typeInto(dialog.getByLabel("Endpoint"), endpoint);
      await reach(dialog.getByLabel("认证方式"));
      await page.keyboard.press("End");
      await page.keyboard.press("Enter");
      await typeInto(dialog.getByLabel("个人 Token"), "example-token");
      await send(
        button(dialog, "测试连通并质检"),
        "POST connections/probe",
        { endpoint, authType: "bearer", token: "example-token" },
        passed,
      );
      await expect(dialog).toContainText(remote);
      data.connections.items = [{ ...personal, lastSyncWarning: warning }];
      await send(
        button(dialog, "保存接入"),
        "POST connections",
        { endpoint, loadingMode: "deferred", token: "example-token" },
        personal,
      );
      const own = row(server);
      await expect(own).toContainText(warning);
      await send(
        own.getByRole("switch"),
        "PATCH connections/" + personal.id,
        { enabled: false, revision: 1 },
        { ...personal, enabled: false },
        "Space",
      );
      await activate(button(own, "删除"));
      await send(
        button(dialog, "确认删除"),
        "DELETE connections/" + personal.id,
        { revision: 1 },
        null,
      );
    });
    test("AC-06 ContextOps 区分窗口统计和单步装配，展示脱敏命中", async ({ page }) => {
      await contextOps(page);
      const overview = page.getByText(/Tool Search/).first();
      await expect(overview).toBeVisible();
      await expect(page.locator("main")).toContainText(/75(\.0)?%/);
      await expect(page.locator("main")).toContainText(/68(\.0)?%/);
      await capture("overview", overview);
      const summary = page.locator("summary").filter({ hasText: "工具组装决策" });
      await activate(summary);
      const detail = summary.locator("..");
      await expect(detail).toContainText(/70(\.0)?%/);
      await expect(detail).toContainText(digest.slice(0, 8));
      await expect(detail).toContainText("Tool Search 激活");
      await expect(detail).toContainText(label);
      await expect(detail).not.toContainText(internalName);
      await capture("assembly", detail);
    });

    test("AC-06 重新展开执行过程，检索摘要和 MCP 短名可读", async ({ page }) => {
      await timeline(page);
      const toggle = page.locator(".analysis-process-toggle");
      await expect(toggle).toContainText("已完成");
      await activate(toggle);
      const list = page.getByRole("list", { name: "执行过程" });
      const search = list.getByRole("button", { name: /检索按需工具/ });
      await activate(search);
      const result = search.locator("..");
      for (const expected of ["大促 排期", "BM25", label, "3 ms"])
        await expect(result).toContainText(expected);
      await activate(list.getByRole("button", { name: /调用 MCP.*get_promotion_schedule/ }));
      await expect(list).toContainText("MCP · " + server);
      await expect(list).not.toContainText(internalName);
      await capture("timeline", list);
    });
  });
}
