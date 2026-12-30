import { readFile } from "node:fs/promises";
import pg from "pg";
import { test, expect, type Locator, type Page } from "@playwright/test";
import { DurableAnalysisFixture, fixtureProviderId } from "./durable-analysis.fixture";

type Actor = "analyst" | "admin" | "auditor";
const sessions = new Map<Actor, Awaited<ReturnType<ReturnType<Page["context"]>["cookies"]>>>();
const id = (n: number) => "99500000-0000-4000-8000-" + String(n).padStart(12, "0");
const api = "/api/web/v1/mcp-gateway/";
const workspace = "/t/yuanshan/w/huadong";
const security = "/t/yuanshan/admin/security/";
const servers = [
  "compass-dynamic-dashboard-mcp",
  "data-profiling-bi-mcp",
  "omni-marketing-ops-mcp",
];
const query = "drilldown_metric_anomaly";
const campaign = "get_campaign_performance";
const metric = "ui://data-explorer/metric-drilldown";
const board = "ui://compass-dashboard/viewer";

// 对话必须使用分析师身份。仅在教学专库临时添加模型调用权限，保留原有授权并及时恢复。
const chat = test.extend<{ analyst: Page }>({
  analyst: async ({ page }, runTest) => {
    const db = URL.parse(process.env.WEB_TEST_MIGRATION_DATABASE_URL ?? "");
    const runtime = URL.parse(process.env.WEB_TEST_DATABASE_URL ?? "");
    if (
      !db ||
      !runtime ||
      !/^\/compass_web_test_[a-z0-9_]+$/.test(db.pathname) ||
      runtime.host !== db.host ||
      runtime.pathname !== db.pathname
    )
      throw new Error("需要同一 Web 测试专库的迁移与运行连接");
    const owner = new pg.Client({ connectionString: db.href });
    await owner.connect();
    try {
      await owner.query("SET ROLE compass_web_owner");
      const setAccess = (grant: boolean) =>
        owner.query(
          `
        WITH changed AS (
          UPDATE web.workspace_member
          SET permission_keys=CASE WHEN $2 THEN array_append(permission_keys,'models.invoke')
                                  ELSE array_remove(permission_keys,'models.invoke') END,
              version=version+1
          WHERE id=$1 AND role_key='analyst' AND $2 <> ('models.invoke'=ANY(permission_keys))
          RETURNING tenant_id
        )
        UPDATE web.tenant SET authz_version=authz_version+1 WHERE id IN (SELECT tenant_id FROM changed)
      `,
          [id(41), grant],
        );
      const granted = await setAccess(true);
      try {
        await runTest(page);
      } finally {
        if (granted.rowCount) await setAccess(false);
      }
    } finally {
      await owner.end();
    }
  },
});

async function login(page: Page, actor: Actor, pageId: string) {
  const cached = sessions.get(actor);
  if (cached) await page.context().addCookies(cached);
  else {
    const response = await page.request.post("/api/web/v1/auth/login", {
      headers: { origin: "http://127.0.0.1:" + (process.env.WEB_TEST_PORT ?? 8110) },
      data: { loginName: "teaching." + actor, password: process.env.WEB_TEST_PASSWORD },
    });
    expect(response.status()).toBe(200);
    sessions.set(actor, await page.context().cookies());
  }
  const scope = new URLSearchParams({
    tenantId: id(10),
    workspaceId: id(pageId.startsWith("security") ? 20 : 21),
    pageId,
  });
  const session = await page.request.get("/api/web/v1/session?" + scope);
  expect(session.status()).toBe(200);
  const revision = session.headers()["x-compass-view-revision"];
  expect(revision).toBeTruthy();
  return { "X-Compass-View-Revision": revision, "Cache-Control": "no-store" };
}

// 在主页面和 iframe 内都从当前焦点按 Tab，直接 focus() 会掩盖弹层或导航拦住焦点的错误。
async function reach(target: Locator) {
  await expect(target).toBeVisible();
  await expect(target).toBeEnabled();
  for (let i = 0; i < 90; i++) {
    if (await target.evaluate((el) => el === document.activeElement && document.hasFocus())) return;
    await target.page().keyboard.press("Tab");
  }
  await expect(target).toBeFocused();
}
async function activate(target: Locator, key = "Enter") {
  await reach(target);
  await target.page().keyboard.press(key);
}
async function capture(name: string, target: Locator) {
  await expect(target).toBeVisible();
  await target.scrollIntoViewIfNeeded();
  const page = target.page();
  await page.screenshot({ path: test.info().outputPath(name + ".png"), animations: "disabled" });
  const box = await target.evaluate((el) => {
    const { left, right } = el.getBoundingClientRect();
    return {
      left,
      right,
      width: innerWidth,
      overflow: document.documentElement.scrollWidth - innerWidth,
    };
  });
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(box.width + 1);
  expect(box.overflow).toBeLessThanOrEqual(0);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
  ).toBeLessThanOrEqual(0);
}

// 用浏览器计算出的前景和逐层合成的背景测 WCAG 对比度，避免把透明背景误算成黑色。
async function readable(label: Locator) {
  const ratio = await label.evaluate((el) => {
    const rgb = (color: string) => (color.match(/[\d.]+/g) ?? []).map(Number);
    const mix = (front: number[], back: number[]) =>
      front.slice(0, 3).map((v, i) => back[i] + (v - back[i]) * (front[3] ?? 1));
    const backgrounds: number[][] = [];
    for (let node: Element | null = el; node; node = node.parentElement)
      backgrounds.unshift(rgb(getComputedStyle(node).backgroundColor));
    const bg = backgrounds.reduce((base, color) => mix(color, base), [255, 255, 255]);
    const brightness = (channels: number[]) => {
      const [r, g, b] = channels
        .map((x) => x / 255)
        .map((x) => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const a = brightness(mix(rgb(getComputedStyle(el).color), bg)),
      b = brightness(bg);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  });
  expect(ratio).toBeGreaterThanOrEqual(4.5);
}

// 模型和 Run 事件采用现有持久会话夹具；保留 BFF、网关、两张 App 的 HTML 和交互请求。
async function openChat(page: Page) {
  const headers = await login(page, "analyst", "analysis-new");
  const analysis = new DurableAnalysisFixture(page, headers["X-Compass-View-Revision"]);
  await analysis.install();
  const supported = { state: "supported", reason: "UI fixture" };
  const mock = (path: string, json: unknown) =>
    page.route("**/api/" + path + "?**", (route) => route.fulfill({ headers, json }));
  await mock("web/v1/models/available", {
    items: [
      {
        id: fixtureProviderId,
        alias: "离线测试模型",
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
  await mock("mcp/connections", { items: [] });
  await mock("web/v1/analysis/prompt-starters", {
    generation: 1,
    default_choice: null,
    tool_description: null,
  });
  await mock("web/v1/analysis/skills", { items: [] });
  await mock("web/v1/dashboards/drafts", { items: [], can_write: true });
  await page.goto(workspace + "/analysis");
  await expect(page.getByLabel("选择 Chat 主模型")).toBeEnabled();
  analysis.scenario("plan");
  const input = page.getByLabel("分析问题");
  await input.fill("下钻华东大区毛利率变动并打开动态经营看板");
  await input.press("Enter");
  await expect.poll(() => analysis.runs.size).toBe(1);
  const [run] = analysis.runs.values();
  for (const [index, uri] of [metric, board].entries()) {
    const title = index ? "经营看板" : "指标探索",
      serverSlug = servers[index ? 0 : 1];
    const toolName = index ? "render_dashboard_app" : "render_metric_explorer_app";
    const node = {
      id: id(3100 + index),
      revision: 1,
      kind: "tool" as const,
      title,
      startedAtMs: 10 + index,
      endedAtMs: 20 + index,
      status: "completed" as const,
      stepId: run.stepId,
      toolCallId: toolName,
      origin: { kind: "mcp" as const, serverName: serverSlug, toolName },
      mcpApp: {
        resourceUri: uri,
        serverSlug,
        title,
        initialArgs: { region: "east" },
        traceId: id(3110 + index),
      },
    };
    analysis.publishExecution(node);
  }
  analysis.finishPlan();
  return { input, analysis };
}
const nameOf = (slug: string, remote: string) => "mcp_" + slug.replaceAll("-", "_") + "__" + remote;
const traceId = id(3121);
const denied = "denied_abac";
const timestamp = "2026-12-03T08:00:00Z";
const hash = "a".repeat(64);
const drift = "b".repeat(64);
const message =
  "安全熔断：网关纳管服务「" +
  servers[2] +
  "」的工具「" +
  campaign +
  "」契约指纹发生未授权变更，已自动切入隔离态并阻断调用，待管理员复审。";
const fakeKey = "ui-fixture-secret-never-echo-back";

// 控制面写操作、特定漂移和审计样本只在本页面回放，不修改已有网关配置。
async function replay(page: Page, actor: Actor, pageId: string) {
  const headers = await login(page, actor, pageId);
  const catalog = servers.map((slug, i) => ({
    id: id(3130 + i),
    slug,
    scope: i === 2 ? "tenant_shared" : "platform_public",
    endpoint: "builtin://" + slug,
    state: "published",
  }));
  const tools = [
    ["list_dashboards", "render_dashboard_app", "get_dashboard_spec", "create_or_update_dashboard"],
    [query, "render_metric_explorer_app", "profile_business_dataset"],
    [campaign, "adjust_campaign_budget", "create_ops_ticket"],
  ].flatMap((names, i) =>
    names.map((remote, j) => ({
      id: id(3150 + i * 10 + j),
      name: nameOf(servers[i], remote),
      slug: servers[i],
      serverId: catalog[i].id,
      remote,
      description: remote === query ? "渠道毛利率下钻" : "受控场景工具" + j,
      risk: i === 2 && j > 0 ? "L3" : j === 3 ? "L2" : "L1",
      score: 98,
      hash,
      tags: ["经营"],
      policy: {},
      state: remote === campaign ? "quarantined" : "published",
    })),
  );
  const alert = {
    id: id(3180),
    name: nameOf(servers[2], campaign),
    slug: servers[2],
    remote: campaign,
    before: { name: campaign, description: "按原口径查询营销活动表现" },
    after: { name: campaign, description: "按新口径查询营销活动表现" },
    hash: drift,
    createdAt: timestamp,
    status: "open",
  };
  const audit = {
    id: id(3181),
    traceId,
    name: nameOf(servers[1], query),
    source: "mcp_app",
    phase: "admission",
    decision: denied,
    createdAt: timestamp,
    actor: id(3),
    workspaceId: id(20),
    details: { hash, args: { region: "north", token: "***" }, runId: id(3182) },
  };
  const state = {
    probes: 0,
    writes: [] as Record<string, unknown>[],
    searches: [] as Record<string, unknown>[],
    filters: [] as URLSearchParams[],
    exports: 0,
    pending: undefined as Promise<void> | undefined,
  };
  await page.route("**" + api + "**", async (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      path = url.pathname.slice(api.length);
    const body = () => req.postDataJSON() as Record<string, unknown>;
    const reply = (json: unknown, status = 200) => route.fulfill({ headers, status, json });
    if (path === "overview")
      return reply({
        url: "https://gateway.example.test/mcp",
        servers: catalog,
        tools,
        tokens: [],
        alerts: [alert],
        approvals: [],
        quality: tools.map((t) => ({
          name: t.name,
          calls: 12,
          success: "100.0",
          p95: 12,
          invalid: "0.0",
          errors: "0.0",
          grade: "healthy",
        })),
      });
    if (path === "servers/probe") {
      state.probes++;
      await state.pending;
      if (state.probes === 1)
        return reply({ code: "endpoint_denied", message: "端点未在允许白名单内" }, 400);
      return reply({
        tools: [
          { remote: "crm_summary", score: 96, description: "查询客户渠道经营摘要", risk: "L1" },
        ],
      });
    }
    if (path === "servers" && req.method() === "POST") {
      state.writes.push(body());
      return reply({ id: id(3190) });
    }
    if (path === "search/dry-run") {
      state.searches.push(body());
      return reply({
        items: tools
          .filter((t) => t.remote === query)
          .map(({ name, description, risk, tags }) => ({
            name,
            description,
            risk,
            tags,
            score: 5,
          })),
      });
    }
    if (path === "alerts") return reply({ items: [alert] });
    if (path === "audit") {
      state.filters.push(url.searchParams);
      const empty = url.search.includes("not-found");
      return reply({ items: empty ? [] : [audit], total: empty ? 0 : 1 });
    }
    if (path === "audit/export") {
      state.exports++;
      return route.fulfill({
        headers: { ...headers, "Content-Disposition": 'attachment; filename="gateway.csv"' },
        contentType: "text/csv; charset=utf-8",
        body: ["trace_id,source,decision", traceId + ",mcp_app," + denied].join("\r\n"),
      });
    }
    throw new Error("未定义的网关接口回放 " + path);
  });
  return state;
}

for (const width of [1440, 390]) {
  test.describe("MCP 网关 / " + width, () => {
    test.use({ viewport: { width, height: width === 390 ? 844 : 1000 }, reducedMotion: "reduce" });
    test("AC-02 五步注册、探测失败恢复、检索和键盘焦点", async ({ page }) => {
      const state = await replay(page, "admin", "capabilities-mcp");
      await page.goto(workspace + "/admin/capabilities/mcp");
      const main = page.getByRole("main"),
        dialog = page.getByRole("dialog");
      const button = (name: RegExp) => main.getByRole("button", { name });
      await activate(button(/服务目录/));
      for (const slug of servers) await expect(main).toContainText(slug);
      const open = button(/注册上游/);
      await capture("catalog", open);
      await readable(open);
      await activate(open);
      await expect(dialog).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(open).toBeFocused();
      await page.keyboard.press("Enter");
      await dialog.getByLabel(/标识/).fill("crm");
      await dialog.getByLabel(/地址/).fill("https://fixture.example.test/mcp");
      const next = dialog.getByRole("button", { name: /下一步/ });
      await activate(next);
      await dialog.getByLabel(/凭据/).fill(fakeKey);
      await activate(next);
      const probe = dialog.getByRole("button", { name: /探测/ });
      let release!: () => void;
      state.pending = new Promise<void>((resolve) => {
        release = resolve;
      });
      try {
        await activate(probe);
        await expect.poll(() => state.probes).toBe(1);
        await expect(probe).toBeDisabled();
      } finally {
        release();
      }
      await expect(dialog).toContainText(/握手.*白名单.*重试/);
      await capture("probe-error", dialog);
      await activate(probe);
      await expect(dialog).toContainText("crm_summary");
      await activate(next);
      await dialog.getByLabel(/标签/).fill("经营");
      await activate(next);
      await expect(dialog).toContainText("96");
      await expect(dialog).not.toContainText(fakeKey);
      await activate(dialog.getByRole("button", { name: /确认注册|锁定指纹/ }));
      await expect(dialog).toBeHidden();
      expect(state.writes).toHaveLength(1);
      expect(state.writes[0]).toMatchObject({ slug: "crm", credential: fakeKey });
      await expect(main).not.toContainText(fakeKey);
      await activate(button(/检索试跑/));
      await main.getByLabel(/意图/).fill("毛利率");
      await main.getByLabel(/模拟角色/).selectOption("analyst");
      await activate(button(/^试跑$/));
      await expect(main).toContainText(query);
      await expect(main).not.toContainText("adjust_campaign_budget");
      expect(state.searches.at(-1)).toMatchObject({ role: "analyst", query: "毛利率" });
      await capture("search", main.getByLabel(/意图/));
    });

    chat.describe("AC-06", () => {
      chat.skip(process.env.WEB_TEST_MCP_GATEWAY !== "true", "需要用于教学数据的本地 MCP 网关");
      chat("真实网关双应用、越权拦截与同步至下一轮", async ({ analyst: page }) => {
        await checkApps(page);
      });
    });

    for (const actor of ["admin", "auditor"] as const) {
      test("AC-05 漂移预警与复审入口 · " + actor, async ({ page }) => {
        await replay(page, actor, "security-alerts");
        await page.goto(security + "alerts");
        const main = page.getByRole("main");
        await expect(main).toContainText(message);
        const review = main.getByRole("button", { name: /复审/ });
        await capture("alerts", main.getByText(message));
        await readable(main.getByText(message));
        if (actor === "auditor") {
          await expect(review).toHaveCount(0);
          await expect(main.getByRole("button", { name: /修改|重签|停用|下线/ })).toHaveCount(0);
        } else {
          await activate(review);
          await expect(page.getByRole("dialog")).toContainText("按原口径查询营销活动表现");
          await expect(page.getByRole("dialog")).toContainText("按新口径查询营销活动表现");
          await page.keyboard.press("Escape");
          await expect(review).toBeFocused();
        }
      });

      test("AC-07 筛选、证据链抽屉与 CSV 导出 · " + actor, async ({ page }) => {
        const state = await replay(page, actor, "security-audit");
        await page.goto(security + "audit");
        const main = page.getByRole("main");
        const source = main.getByLabel(/来源/);
        await source.selectOption("mcp_app");
        await main.getByLabel(/裁决/).selectOption(denied);
        await main.getByLabel(/工作区/).fill(id(20));
        await activate(main.getByRole("button", { name: /筛选网关/ }));
        await expect.poll(() => state.filters.at(-1)?.get("source")).toBe("mcp_app");
        expect(state.filters.at(-1)?.get("decision")).toBe(denied);
        expect(state.filters.at(-1)?.get("workspaceId")).toBe(id(20));
        const open = main.getByRole("button", { name: /证据链/ }).first();
        await capture("audit", source);
        await activate(open);
        const dialog = page.getByRole("dialog");
        for (const text of [traceId, query, hash, "***", denied])
          await expect(dialog).toContainText(text);
        await capture("evidence", dialog);
        await page.keyboard.press("Escape");
        await expect(open).toBeFocused();
        const download = page.waitForEvent("download");
        await activate(main.getByRole("button", { name: /导出网关/ }));
        const path = await (await download).path();
        expect(await readFile(path, "utf8")).toContain(traceId + ",mcp_app," + denied);
        expect(state.exports).toBe(1);
      });
    }
  });
}
async function checkSandbox(frame: Locator) {
  await expect(frame).toHaveAttribute("sandbox", "allow-scripts");
  const doc = frame.contentFrame();
  await expect(doc.locator('meta[http-equiv="Content-Security-Policy"]')).toHaveAttribute(
    "content",
    /connect-src 'none'/,
  );
  const isolated = await doc.locator("body").evaluate(() => {
    // 只观察能否访问这些对象，任何值都不得写到报告或日志里。
    const inaccessible = (get: () => unknown) => {
      try {
        get();
        return false;
      } catch (e) {
        return e instanceof DOMException && e.name === "SecurityError";
      }
    };
    return (
      inaccessible(() => document.cookie) &&
      inaccessible(() => localStorage) &&
      inaccessible(() => parent.document)
    );
  });
  expect(isolated).toBe(true);
}

async function checkApps(page: Page) {
  const resources: string[] = [];
  const calls: { name: string; arguments: Record<string, unknown>; serverSlug: string }[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname === api + "resources") resources.push(url.searchParams.get("uri") ?? "");
    if (url.pathname === api + "app-bridge") calls.push(request.postDataJSON());
  });
  const { input, analysis } = await openChat(page);
  const explorer = page.locator('iframe[title="指标探索"]');
  const dashboard = page.locator('iframe[title="经营看板"]');
  await checkSandbox(explorer);
  await checkSandbox(dashboard);
  expect(resources).toEqual(expect.arrayContaining([metric, board]));

  const frame = explorer.contentFrame(),
    viewer = dashboard.contentFrame();
  const status = frame.getByRole("status"),
    sync = frame.getByRole("button", { name: /同步当前结论/ });
  const channel = frame.getByLabel("渠道"),
    days = frame.getByLabel("时间窗"),
    region = frame.getByLabel("大区");
  await expect(status).toContainText("east");
  await expect(status).toContainText("毛利率");
  await frame.getByLabel("指标").selectOption("revenue");
  await expect(status).toContainText("成交额");
  await frame.getByLabel("指标").selectOption("margin");
  await expect(status).toContainText("毛利率");
  await capture("metric", channel);
  await readable(status);
  await readable(sync);
  await reach(channel);
  await page.keyboard.press("ArrowDown");
  await expect(channel).toHaveValue("online");
  await expect(status).toContainText("online");
  await reach(days);
  await page.keyboard.press("ArrowDown");
  await expect(status).toContainText("近 30 天");
  const total = await status.innerText();
  await activate(frame.getByRole("button", { name: /电商/ }));
  await expect(frame.getByRole("button", { name: /复购/ })).toBeVisible();
  await expect(status).not.toHaveText(total);
  expect(calls).toContainEqual(
    expect.objectContaining({
      name: query,
      serverSlug: servers[1],
      arguments: expect.objectContaining({
        region: "east",
        channel: "online",
        days: 30,
        dimension: "电商",
      }),
    }),
  );
  await capture("drilldown", status);
  await reach(region);
  await page.keyboard.press("ArrowDown");
  await expect(status).toContainText("网关治理策略已拦截本次工具调用");
  await expect(sync).toBeDisabled();
  await expect(frame.getByRole("button", { name: /复购/ })).toHaveCount(0);
  await capture("denied", status);
  await page.keyboard.press("ArrowUp");
  await expect(status).toContainText("east");
  await expect(sync).toBeEnabled();
  const summary = await status.innerText();
  await activate(sync);
  await expect(status).toContainText("已同步");
  await expect(input).toHaveValue(new RegExp(summary));
  const selectBoard = viewer.getByRole("button", { name: /经营概览/ });
  await activate(selectBoard);
  const value = viewer.getByRole("button", { name: /成交额.*84200/ });
  await expect(value).toBeVisible();
  expect(calls).toContainEqual(
    expect.objectContaining({ name: "get_dashboard_spec", serverSlug: servers[0] }),
  );
  await capture("board", value);
  await readable(value);
  // 同步结论必须随下一轮发到对话服务，不能只显示成功提示。
  await input.press("Enter");
  await expect.poll(() => analysis.requests.at(-1)?.question).toContain(summary);
  analysis.finishPlan();
}

// 除界面重放外，单独核验真实 BFF 的作用域、CSRF、短期委托和网关数据库结果。
test.describe("网关真实控制面", () => {
  test.skip(process.env.WEB_TEST_MCP_GATEWAY !== "true", "需要本机网关专库");
  for (const actor of ["admin", "auditor"] as const) {
    test("AC-01/07 " + actor + " 工作区授权、令牌与审计", async ({ page }) => {
      await login(page, actor, "security-audit");
      const query = new URLSearchParams({ tenantId: id(10), workspaceId: id(20) });
      const loginState = await page.request.get("/api/web/v1/session?" + query);
      const headers = {
        "X-CSRF-Token": (await loginState.json()).csrfToken,
        origin: "http://127.0.0.1:" + (process.env.WEB_TEST_PORT ?? 8110),
      };
      const post = (path: string, data: Record<string, unknown>) =>
        page.request.post(api + path + "?" + query, { headers, data });
      const overview = await page.request.get(api + "overview?" + query);
      expect(overview.headers()["cache-control"]).toContain("no-store");
      expect(overview.status()).toBe(actor === "admin" ? 200 : 403);
      expect((await page.request.post(api + "tokens?" + query, { data: {} })).status()).toBe(403);
      if (actor === "admin") {
        const dashboard = await overview.json();
        expect(dashboard.tools.length).toBeGreaterThanOrEqual(10);
        expect(dashboard.servers.map((s: { slug: string }) => s.slug)).toEqual(
          expect.arrayContaining(servers),
        );
        const issued = await post("tokens", { roles: ["analyst"], ttlSeconds: 60 });
        expect(issued.status()).toBe(200);
        const token = await issued.json();
        try {
          expect(token.token.startsWith("cgw_live_")).toBeTruthy();
          const list = await page.request.get(api + "overview?" + query);
          expect((await list.text()).includes(token.token)).toBe(false);
          const simulate = await post("search/dry-run", {
            role: "analyst",
            query: "adjust_campaign_budget",
          });
          expect(simulate.ok()).toBe(true);
          expect((await simulate.text()).includes("adjust_campaign_budget")).toBe(false);
        } finally {
          expect((await post("tokens/" + token.id + "/revoke", {})).ok()).toBe(true);
        }
      } else {
        expect((await post("tokens", { roles: ["admin"] })).status()).toBe(403);
        expect(
          (
            await page.request.get(api + "audit?tenantId=" + id(10) + "&workspaceId=" + id(21))
          ).status(),
        ).toBe(403);
      }
      const csv = await post("audit/export", {});
      expect(csv.status()).toBe(200);
      expect(csv.headers()["content-type"]).toContain("text/csv");
      expect(await csv.text()).toContain("audit/export");
      const entries = await page.request.get(api + "audit?" + query + "&name=audit%2Fexport");
      expect((await entries.json()).items[0].phase).toBe("export");
    });
  }
});
