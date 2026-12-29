import { readFile } from "node:fs/promises";
import pg from "pg";
import { DurableAnalysisFixture, fixtureProviderId } from "./durable-analysis.fixture";
import { test, expect, type Locator, type Page } from "@playwright/test";
import type { components } from "../../src/generated/api";

type Schema = components["schemas"];
type Actor = "analyst" | "viewer";
const id = (n: number) => "99500000-0000-4000-8000-" + String(n).padStart(12, "0");
const sessions = new Map<Actor, Awaited<ReturnType<ReturnType<Page["context"]>["cookies"]>>>();

// 教学分析师默认不能调用模型。仅给专用测试库的华东成员临时补上该项，模型请求始终由浏览器拦截。
const conversation = test.extend<{ analystPage: Page }>({
  analystPage: async ({ page }, runTest) => {
    const migration = URL.parse(process.env.WEB_TEST_MIGRATION_DATABASE_URL ?? "");
    const runtime = URL.parse(process.env.WEB_TEST_DATABASE_URL ?? "");
    if (
      !runtime ||
      !migration ||
      !/^\/compass_web_test_[a-z0-9_]+$/.test(runtime.pathname) ||
      migration.host !== runtime.host ||
      migration.pathname !== runtime.pathname
    )
      throw new Error("需要同一专用 Web 测试库的运行与迁移连接");
    const owner = new pg.Client({ connectionString: migration.href });
    await owner.connect();
    try {
      await owner.query("SET ROLE compass_web_owner");
      // 权限与租户版本一并更新，清理时保留测试开始前已有的授权。
      const change = (enabled: boolean) =>
        owner.query(
          `
        WITH changed AS (
          UPDATE web.workspace_member
          SET permission_keys=CASE WHEN $2 THEN array_append(permission_keys,'models.invoke')
                                  ELSE array_remove(permission_keys,'models.invoke') END,
              version=version+1
          WHERE id=$1 AND $2 <> ('models.invoke'=ANY(permission_keys))
          RETURNING tenant_id
        )
        UPDATE web.tenant SET authz_version=authz_version+1 WHERE id IN (SELECT tenant_id FROM changed)
      `,
          [id(41), enabled],
        );
      const granted = await change(true);
      try {
        await runTest(page);
      } finally {
        if (granted.rowCount) await change(false);
      }
    } finally {
      await owner.end();
    }
  },
});

// 真实教学会话按角色复用，权限与视图版本每个场景重新读取。查看者仅加入总部。
async function login(page: Page, actor: Actor, pageId: string) {
  const origin = "http://127.0.0.1:" + (process.env.WEB_TEST_PORT ?? 8110);
  const cookies = sessions.get(actor);
  if (cookies) {
    await page.context().addCookies(cookies);
  } else {
    const response = await page.request.post("/api/web/v1/auth/login", {
      headers: { origin },
      data: { loginName: "teaching." + actor, password: process.env.WEB_TEST_PASSWORD },
    });
    expect(response.status()).toBe(200);
    sessions.set(actor, await page.context().cookies());
  }
  const tenantId = id(10);
  const workspaceId = id(actor === "viewer" ? 20 : 21);
  const workspace = "/t/yuanshan/w/" + (actor === "viewer" ? "zongbu" : "huadong");
  const response = await page.request.get(
    "/api/web/v1/session?" + new URLSearchParams({ pageId, tenantId, workspaceId }),
  );
  expect(response.status()).toBe(200);
  const revision = response.headers()["x-compass-view-revision"];
  expect(revision).toBeTruthy();
  const headers = { "X-Compass-View-Revision": revision, "Cache-Control": "no-store" };
  return { workspace, tenantId, workspaceId, revision, headers };
}

const boardId = id(3001);
const draftId = id(3002);
const reportId = id(3003);
const title = "华东全渠道经营表现";
const reportTitle = "全渠道深度复盘报告" + "（按渠道拆解销售额与退货率及投放变化）".repeat(3);
const busy = "正在核验权限并更新看板资产…";
const denied = "当前账号未获得该卡片关联指标或数据连接的访问授权，数值已隐藏。";
const emptyReport = "当前分类下暂无已归档的分析报告或图表视图。";
const date = "2026-10-31T08:00:00Z";
const script = '<script id="asset-check">document.title="脚本未被过滤"</script>';

async function installAssets(page: Page, actor: Actor = "analyst", pageId = "boards-overview") {
  const session = await login(page, actor, pageId);
  const can_write = actor === "analyst";
  const state = {
    empty: false,
    revoked: false,
    source: id(3004),
    run: "",
    queries: [] as Record<string, unknown>[],
    publications: [] as Record<string, unknown>[],
    refreshes: 0,
    reports: [] as URLSearchParams[],
    pending: undefined as Promise<void> | undefined,
  };
  const board: Schema["DashboardItem"] = {
    id: boardId,
    title,
    category: "channels",
    refresh_health: "healthy",
    refreshed_at: date,
    published_at: date,
    report_id: reportId,
    can_write,
    summary: { label: "销售总额", value: 12880 },
    get source_session_id() {
      return state.source;
    },
  };
  // 撤权时移除原数据与批注。浏览器必须清掉上次查询中的图表和缓存数字。
  function detail(value = 12880): Schema["DashboardDetail"] {
    const sales: Schema["DashboardCard"] = {
      id: "sales",
      title: "销售总额",
      type: "kpi_card",
      unit: "元",
      polarity: "up_good",
      value,
      dataset_id: "sales_daily",
      axis: "single",
      span: 3,
      format: "number",
      dimension: "channel",
      metric: "gmv",
      secondary: null,
      delta: 0.08,
      series: [],
      masked: false,
    };
    const combo: Schema["DashboardCard"] = {
      ...sales,
      id: "combo",
      title: "销售额与净 ROI",
      type: "dual_axis_combo",
      secondary: "net_roi",
      axis: "dual",
      span: 6,
      series: [
        { label: "直营", value: value * 0.6, secondary: 2.61, share: null },
        { label: "直播", value: value * 0.4, secondary: 1.74, share: null },
      ],
    };
    const cards: Schema["DashboardCard"][] = [
      sales,
      {
        ...sales,
        id: "returns",
        title: "退货率",
        unit: "%",
        value: 0.098,
        metric: "return_rate",
        format: "percent",
        delta: 0.021,
        polarity: "down_good",
      },
      combo,
      {
        ...sales,
        span: 6,
        id: "share",
        title: "销售构成",
        type: "stacked_composition",
        series: [
          { label: "直营", value: value * 0.6, share: 60, secondary: null },
          { label: "直播", value: value * 0.4, share: 40, secondary: null },
        ],
      },
      {
        ...sales,
        span: 6,
        id: "trend",
        title: "销售趋势",
        type: "trend_line",
        series: [
          { label: "周一", value: 400, secondary: null, share: null },
          { label: "周二", value: 550, secondary: null, share: null },
        ],
      },
      { ...combo, id: "ranking", title: "渠道排名", type: "ranking_table", axis: "single" },
    ];
    return {
      ...board,
      excerpt: state.revoked ? "" : "本期关注直播退货对净 ROI 的影响。",
      summary: { label: "销售总额", value: state.revoked ? null : value },
      days: 30,
      daily: false,
      can_write,
      filters: { region: ["华东", "华南"], channel: ["直营", "直播"] },
      cards: state.revoked
        ? cards.map((c) => ({ ...c, masked: true, value: null, delta: null, series: [] }))
        : cards,
      callouts: state.revoked ? [] : [{ card_id: "combo", text: "直播退货拉低净 ROI。" + script }],
      warnings: [],
    };
  }
  await page.route(/\/api\/web\/v1\/(dashboards|reports)(?:\/|\?)/, async (route) => {
    const request = route.request(),
      { pathname, searchParams: params } = new URL(request.url());
    expect(params.get("tenantId")).toBe(session.tenantId);
    expect(params.get("workspaceId")).toBe(session.workspaceId);
    const send = (json: unknown, status = 200) =>
      route.fulfill({ headers: session.headers, json, status });
    const path = pathname.slice("/api/web/v1/".length);
    if (path === "dashboards")
      return send({
        can_write,
        items: state.empty ? [] : [board, { ...board, id: id(3005), title: "渠道复购概览" }],
      });
    if (path === "dashboards/drafts") {
      expect(params.get("run_id")).toBe(state.run);
      return send({
        can_write,
        items: [
          {
            ...detail(),
            id: draftId,
            title: "全渠道经营初稿",
            category: "overview",
            published_at: null,
            report_id: null,
          },
        ],
        evolution: null,
      } satisfies Schema["DashboardDrafts"]);
    }
    if (path === "dashboards/" + boardId) return send(detail());
    if (path === "dashboards/" + id(3005))
      return send({ ...detail(), id: id(3005), title: "渠道复购概览" });
    if (path === "dashboards/" + boardId + "/query") {
      expect(request.method()).toBe("POST");
      state.queries.push(request.postDataJSON());
      return send(detail(4921));
    }
    if (path === "dashboards/publish" || path === "dashboards/" + boardId + "/refresh") {
      expect(request.method()).toBe("POST");
      expect(can_write).toBe(true);
      if (path.endsWith("/publish")) state.publications.push(request.postDataJSON());
      else state.refreshes++;
      // 用受控响应停在提交中，再注入可重试的失败，避免固定延时造成偶发误判。
      if (state.pending) {
        await state.pending;
        return send({ error: { code: "unavailable", message: "看板更新失败，请重试。" } }, 503);
      }
      return send(detail(13890));
    }
    const entries: Schema["ReportItem"][] = (
      [
        { id: reportId, title: reportTitle, kind: "reports" },
        { id: id(3006), title: "渠道销售图表", kind: "charts" },
        { id: id(3007), title: "销售明细快照", kind: "data" },
      ] as const
    ).map((item) => ({
      ...item,
      category: "channels",
      published_at: date,
      excerpt: "按区域核对销售变化",
      dashboard_id: boardId,
      source_session_id: state.source,
    }));
    if (path === "reports") {
      state.reports.push(params);
      const kind = params.get("kind");
      const items = entries
        .filter((item) => kind === "all" || item.kind === kind)
        .filter((item) => item.title.includes(params.get("q") ?? ""))
        .filter(
          () =>
            !state.revoked && (!params.get("category") || params.get("category") === "channels"),
        );
      return send({ items, total: items.length } satisfies Schema["ReportList"]);
    }
    if (path.startsWith("reports/")) {
      const key = path.split("/")[1];
      const entry = entries.find((item) => item.id === key && item.kind === params.get("kind"));
      if (!entry) throw new Error("报告 ID 与归档类型不匹配");
      return send({
        ...entry,
        masked: state.revoked,
        markdown_body: state.revoked
          ? ""
          : "## 销售复盘结论\n\n年度销售额 [[sales:12880]] 元。\n\n" +
            script +
            "\n\n| 渠道 | 明细 |\n|---|---|\n| 直营 | " +
            "long-unbreakable-cell".repeat(20) +
            " |",
        cards: detail().cards,
      } satisfies Schema["ReportDetail"]);
    }
    throw new Error("未声明的看板或报告请求 " + path);
  });
  return { ...session, state };
}

async function reach(target: Locator) {
  await expect(target).toBeVisible();
  await expect(target).toBeEnabled();
  // 从当前焦点真实按 Tab，确保窄屏导航和弹窗没有把键盘用户挡在外面。
  for (let step = 0; step < 65; step++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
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
  await target
    .page()
    .screenshot({ path: test.info().outputPath(name + ".png"), animations: "disabled" });
  const box = await target.evaluate((el) => {
    const { left, right } = el.getBoundingClientRect();
    return { left, right, width: innerWidth, document: document.documentElement.scrollWidth };
  });
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(box.width + 1);
  expect(box.document).toBeLessThanOrEqual(box.width);
}

// 按 WCAG 相对亮度公式逐项实测颜色。列表标题、摘要和日期可能继承不同的前景色。
async function readable(row: Locator) {
  const minimum = await row.evaluate((root) => {
    const luminance = (color: string) => {
      const [r, g, b] = (color.match(/[\d.]+/g) ?? []).slice(0, 3).map((v) => {
        const c = Number(v) / 255;
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const ratios = [root, ...root.querySelectorAll("*")]
      .filter(
        (el) =>
          el.getClientRects().length > 0 &&
          [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent?.trim()),
      )
      .map((el) => {
        let bg = el;
        while (bg.parentElement && getComputedStyle(bg).backgroundColor === "rgba(0, 0, 0, 0)")
          bg = bg.parentElement;
        const a = luminance(getComputedStyle(el).color);
        const b = luminance(getComputedStyle(bg).backgroundColor);
        return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      });
    return ratios.length ? Math.min(...ratios) : 0;
  });
  expect(minimum).toBeGreaterThanOrEqual(4.5);
}

async function startAnalysis(page: Page, session: Awaited<ReturnType<typeof installAssets>>) {
  const { workspace, state, revision, headers } = session;
  const analysis = new DurableAnalysisFixture(page, revision);
  await analysis.install();
  const supported = { state: "supported", reason: "UI fixture" };
  const get = (path: string, json: unknown) =>
    page.route("**/api/" + path + "?**", (route) => route.fulfill({ headers, json }));
  await get("web/v1/models/available", {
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
  await get("mcp/connections", { items: [] });
  await get("web/v1/analysis/prompt-starters", {
    generation: 1,
    default_choice: null,
    tool_description: null,
  });
  await get("web/v1/analysis/skills", { items: [] });
  await page.goto(workspace + "/analysis");
  await expect(page.getByLabel("选择 Chat 主模型")).toBeEnabled();
  // 用可手动完成的计划场景，在触发草稿查询前绑定这次生成的 Run 和会话 ID。
  analysis.scenario("plan");
  const input = page.getByLabel("分析问题");
  await input.fill("生成全渠道经营表现看板和复盘报告");
  await input.press("Enter");
  await expect.poll(() => analysis.runs.size).toBe(1);
  const run = [...analysis.runs.values()][0];
  state.source = run.sessionId;
  state.run = run.id;
  analysis.finishPlan();
}

async function failedWrite(
  button: Locator,
  state: Awaited<ReturnType<typeof installAssets>>["state"],
) {
  let resolve!: () => void;
  state.pending = new Promise<void>((done) => {
    resolve = done;
  });
  try {
    await activate(button);
    await expect(button.page().getByText(busy, { exact: true })).toBeVisible();
    await expect(button).toBeDisabled();
  } finally {
    resolve();
    state.pending = undefined;
  }
  await expect(button.page().getByText(/失败.*重试/)).toBeVisible();
  await expect(button).toBeEnabled();
}

for (const width of [1440, 390]) {
  test.describe("AC-02 / " + width, () => {
    test.use({ viewport: { width, height: width === 390 ? 844 : 1000 }, reducedMotion: "reduce" });

    conversation(
      "对话预览、键盘取消、发布失败重试、跳回来源会话",
      async ({ analystPage: page }) => {
        const assets = await installAssets(page, "analyst", "analysis-new");
        await startAnalysis(page, assets);
        const open = page.getByRole("button", { name: "发布看板", exact: true });
        await capture("preview", open);
        await expect(page.getByText("已核验")).toBeVisible();
        await expect(page.getByText("本期关注直播退货对净 ROI 的影响。")).toBeVisible();
        await expect(page.getByRole("img", { name: /销售额与净 ROI/ })).toBeVisible();
        await activate(open);
        const modal = page.getByRole("dialog");
        await expect(modal).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(open).toBeFocused();
        await page.keyboard.press("Enter");
        const name = modal.getByLabel("看板名称");
        await name.fill(title);
        await modal.getByLabel("分组").selectOption("channels");
        await modal.getByRole("checkbox", { name: /复盘报告/ }).check();
        const daily = modal.getByRole("checkbox", { name: /每日/ });
        await expect(daily).not.toBeChecked();
        await activate(daily, "Space");
        const submit = modal.getByRole("button", { name: "确认发布" });
        await capture("publish", submit);
        await failedWrite(submit, assets.state);
        await expect(name).toHaveValue(title);
        await activate(submit);
        await expect(modal).toBeHidden();
        expect(assets.state.publications).toEqual(
          Array(2).fill({
            draft_id: draftId,
            title,
            category: "channels",
            daily: true,
            save_report: true,
          }),
        );
        await expect(page).toHaveURL(new RegExp("boards.*boardId=" + boardId));
        await activate(page.getByRole("link", { name: "返回分析会话" }));
        await expect(page).toHaveURL(assets.workspace + "/analysis?session=" + assets.state.source);
        await expect(page.getByText("已核对两周渠道变化与商品贡献。")).toBeVisible();
      },
    );

    test("旧分类入口、同类看板切换、KPI 极性、图表与筛选、刷新重试", async ({ page }) => {
      const { state, workspace } = await installAssets(page);
      await page.goto(workspace + "/boards/channels");
      const main = page.getByRole("main");
      await expect(main.getByText(title)).toBeVisible();
      const nav = page.getByRole("button", { name: "展开导航" });
      if (width === 390) await activate(nav);
      const other = page.getByRole("link", { name: "渠道复购概览" });
      await capture("navigation", other);
      await activate(other);
      await expect(page).toHaveURL(new RegExp("boardId=" + id(3005)));
      await expect(main.getByText("渠道复购概览")).toBeVisible();
      if (width === 390) await activate(nav);
      await expect(other).toHaveAttribute("aria-current", "page");
      await activate(page.getByRole("link", { name: title }));
      await expect(main.getByText(title)).toBeVisible();
      await capture("dashboard", main.getByText("销售总额"));
      await expect(main).toContainText(/12,?880/);
      await expect(main.getByText("↑ +8% 改善")).toBeVisible();
      await expect(main.getByText("↑ +2.1% 风险")).toBeVisible();
      await activate(main.getByText("查看口径", { exact: true }).first());
      await expect(main.getByText(/来源 sales_daily/).first()).toBeVisible();
      if (width === 390) {
        for (const control of [
          main.getByLabel("时间范围"),
          main.getByRole("button", { name: "刷新今日" }),
          main.getByText("查看口径", { exact: true }).first(),
        ]) {
          const box = await control.boundingBox();
          expect(Math.min(box?.width ?? 0, box?.height ?? 0)).toBeGreaterThanOrEqual(44);
        }
      }
      for (const name of [/销售额与净 ROI/, /销售构成/, /销售趋势/]) {
        const image = main.getByRole("img", { name });
        await expect(image).toHaveAccessibleName(/\d+ 至 .+\d+/);
        await expect(image.locator("svg")).toBeVisible();
        await capture("chart-" + name.source, image);
      }
      await expect(main.getByRole("heading", { name: "渠道排名" })).toBeVisible();
      await expect(main.getByText(/直播退货拉低净 ROI/)).toBeVisible();
      await expect(page.locator("script#asset-check")).toHaveCount(0);
      await main.getByLabel("时间范围").selectOption("7");
      await main.getByLabel("区域").selectOption("华南");
      await expect
        .poll(() => state.queries.at(-1))
        .toMatchObject({ days: 7, filters: { region: "华南" } });
      await expect(main).toContainText(/4,?921/);
      await main.getByLabel("时间范围").selectOption("90");
      await expect
        .poll(() => state.queries.at(-1))
        .toMatchObject({ days: 90, filters: { region: "华南" } });
      await main.getByLabel("时间范围").selectOption({ label: "自定义日期" });
      await main.getByLabel("开始日期").fill("2026-10-01");
      await main.getByLabel("结束日期").fill("2026-10-21");
      await activate(main.getByRole("button", { name: "应用日期" }));
      await expect
        .poll(() => state.queries.at(-1))
        .toMatchObject({
          start: "2026-10-01",
          end: "2026-10-21",
          filters: { region: "华南" },
        });
      const refresh = main.getByRole("button", { name: "刷新今日" });
      await failedWrite(refresh, state);
      await expect(main).toContainText(/4,?921/);
      await activate(refresh);
      await expect(main).toContainText(/13,?890/);
      expect(state.refreshes).toBe(2);
      await activate(main.getByRole("link", { name: "查看报告" }));
      await expect(page.getByText("销售复盘结论")).toBeVisible();
      await activate(page.getByRole("dialog").getByRole("link", { name: "查看看板" }));
      await expect(page).toHaveURL(workspace + "/boards?boardId=" + boardId);
      await expect(main.getByText(title)).toBeVisible();
    });

    test("viewer 只读、切换条件后撤权遮蔽、列表不泄露", async ({ page }) => {
      const { state, workspace } = await installAssets(page, "viewer");
      const main = page.getByRole("main");
      await page.goto(workspace + "/boards?boardId=" + boardId);
      await expect(main).toContainText(/12,?880/);
      await expect(page.getByRole("button", { name: /刷新今日|发布看板/ })).toHaveCount(0);
      await activate(main.getByRole("link", { name: "查看报告" }));
      await expect(page.getByText("销售复盘结论")).toBeVisible();
      await page.goto(workspace + "/boards?boardId=" + boardId);
      await expect(main).toContainText(/12,?880/);
      state.revoked = true;
      await main.getByLabel("时间范围").selectOption("7");
      await expect(main.getByText(denied, { exact: true }).first()).toBeVisible();
      await expect(main).not.toContainText(/12,?880|直播退货拉低净 ROI/);
      await expect(main.getByRole("img")).toHaveCount(0);
      await capture("masked", main.getByText(denied, { exact: true }).first());
      await page.goto(workspace + "/reports");
      await expect(main.getByText(emptyReport)).toBeVisible();
      await expect(main).not.toContainText(reportTitle);
    });

    test("空工作区从看板前往分析", async ({ page }) => {
      const { state, workspace } = await installAssets(page);
      state.empty = true;
      await page.goto(workspace + "/boards");
      await expect(page.getByText(/暂无已发布看板/).first()).toBeVisible();
      const generate = page.getByRole("main").getByRole("link", { name: /分析|生成/ });
      await capture("empty", generate);
      await activate(generate);
      await expect(page).toHaveURL(workspace + "/analysis");
    });

    test("四类归档、键盘检索与主题、报告阅读与引用、CSV", async ({ page }) => {
      const { workspace, state } = await installAssets(page, "analyst", "reports-all");
      const main = page.getByRole("main");
      for (const [view, kind, label] of [
        ["", "all", reportTitle],
        ["/reports", "reports", reportTitle],
        ["/charts", "charts", "渠道销售图表"],
        ["/data", "data", "销售明细快照"],
      ]) {
        await page.goto(workspace + "/reports" + view);
        const row = main.getByRole("button", { name: new RegExp(label) });
        await expect(row).toBeVisible();
        expect(state.reports.at(-1)?.get("kind")).toBe(kind);
        const search = main.getByRole("searchbox");
        await reach(search);
        await page.keyboard.insertText("未命中");
        await page.keyboard.press("Enter");
        await expect(main.getByText(emptyReport)).toBeVisible();
        await search.press("ControlOrMeta+a");
        await page.keyboard.insertText(label.slice(0, 3));
        await page.keyboard.press("Enter");
        await expect(row).toBeVisible();
        expect(state.reports.at(-1)?.get("q")).toBe(label.slice(0, 3));
        if (kind === "all") {
          const category = main.getByLabel("主题");
          await category.selectOption("inventory");
          await expect(main.getByText(emptyReport)).toBeVisible();
          await category.selectOption("channels");
          await expect(row).toBeVisible();
        }
        await capture("list-" + kind, row);
        // 按钮自身可能未超出视口，内部长标题却横向溢出了按钮。分别核对三类实际文本。
        await expect(row).toContainText("2026/10/31");
        await expect(row).toContainText("按区域核对销售变化");
        expect(
          await row.evaluate((button) => {
            const box = button.getBoundingClientRect();
            return [...button.children].every((child) => {
              const rect = child.getBoundingClientRect();
              return (
                rect.left >= box.left - 1 &&
                rect.right <= box.right + 1 &&
                child.scrollWidth <= child.clientWidth + 1
              );
            });
          }),
        ).toBe(true);
        await readable(row);
        await row.hover();
        await readable(row);
        await activate(row);
        const drawer = page.getByRole("dialog");
        await expect(drawer).toBeVisible();
        // 原生模态框打开后，列表处于 inert 状态，需要按文本定位背后的当前项。
        await readable(main.locator("button").filter({ hasText: label }));
        if (kind === "reports") {
          await expect(drawer.getByText(/已核验.*2026\/10\/31/)).toBeVisible();
          await expect(drawer.getByText("销售复盘结论")).toBeVisible();
          await expect(page.locator("script#asset-check")).toHaveCount(0);
          await expect(drawer.getByRole("table")).toBeVisible();
          await capture("reading", drawer);
          await activate(drawer.getByRole("button", { name: /12880/ }));
          await expect(drawer.getByText("销售总额")).toBeVisible();
        }
        if (kind === "charts") await expect(drawer.getByRole("img").first()).toBeVisible();
        if (kind === "data") {
          const csv = page.waitForEvent("download");
          await activate(drawer.getByRole("button", { name: /CSV/ }));
          const file = await csv;
          expect(file.suggestedFilename()).toMatch(/\.csv$/i);
          expect(await readFile(await file.path(), "utf8")).toContain("直营");
        }
        await page.keyboard.press("Escape");
        await expect(drawer).toBeHidden();
        await expect(row).toBeFocused();
      }
    });
  });
}
