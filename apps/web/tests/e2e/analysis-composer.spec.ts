import { test, expect, type BrowserContext, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import {
  DurableAnalysisFixture,
  fixtureProviderId as providerId,
} from "./durable-analysis.fixture";

// UI scenarios use real Web login/authorization and a persistent per-test v2 Agent fixture.
const tenantId = "99500000-0000-4000-8000-000000000010";
const workspaceId = "99500000-0000-4000-8000-000000000020";
const origin = `http://127.0.0.1:${process.env.WEB_TEST_PORT ?? 8110}`;
const analysisPath = `/t/${tenantId}/w/${workspaceId}/analysis`;
const password = process.env.WEB_TEST_PASSWORD ?? "teaching-995-only-password";
test.use({ acceptDownloads: true, storageState: process.env.WEB_TEST_STORAGE_STATE });
let authenticatedCookies: Parameters<BrowserContext["addCookies"]>[0] | undefined;

async function enter(page: Page, context: BrowserContext) {
  if (authenticatedCookies) await context.addCookies(authenticatedCookies);
  const sessionPath = `/api/web/v1/session?${new URLSearchParams({ tenantId, workspaceId, pageId: "analysis-new" })}`,
    initial = await context.request.get(sessionPath);
  if (initial.status() === 401) {
    const login = await context.request.post("/api/web/v1/auth/login", {
      headers: { origin },
      data: { loginName: "teaching.admin", password },
    });
    expect(login.status()).toBe(200);
  }
  const session = initial.ok() ? initial : await context.request.get(sessionPath);
  expect(session.status()).toBe(200);
  authenticatedCookies = await context.cookies();
  const revision = session.headers()["x-compass-view-revision"];
  expect(revision).toBeTruthy();
  const supported = { state: "supported", reason: "UI fixture" };
  await page.route("**/api/web/v1/models/available?**", (route) =>
    route.fulfill({
      headers: { "X-Compass-View-Revision": revision, "Cache-Control": "no-store" },
      json: {
        items: [
          {
            id: providerId,
            alias: "DeepSeek V4 Pro",
            api_model: "deepseek-v4-pro",
            kind: "llm",
            capabilities: {
              sync: supported,
              stream: supported,
              tools: supported,
              thinking: supported,
              json_output: supported,
              schema_output: supported,
              reasoning_efforts: ["low", "high", "max"],
            },
          },
        ],
      },
    }),
  );
  const fixture = new DurableAnalysisFixture(page, revision);
  await fixture.install();
  await page.goto(analysisPath);
  await expect(page.locator("[data-protected-root]")).toBeVisible();
  await expect(page.getByLabel("选择 Chat 主模型")).toBeEnabled();
  return fixture;
}

async function expectNoOverflow(page: Page) {
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true);
  const form = await page.locator(".analysis-composer").boundingBox();
  expect(form).not.toBeNull();
  expect(form!.x).toBeGreaterThanOrEqual(0);
  expect(form!.x + form!.width).toBeLessThanOrEqual(page.viewportSize()!.width + 1);
}

const file = (index: number) => ({
  name: `经营分析资料-${String(index).padStart(2, "0")}.pptx`,
  mimeType: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  buffer: Buffer.from(`synthetic attachment ${index}`),
});

test("composer starts centered, docks on the first send, keeps history scrolling separate, and resets", async ({
  page,
  context,
}) => {
  const model = await enter(page, context);
  const state = page.locator("section[data-chat-state]");
  const form = page.locator(".analysis-composer");
  const input = page.getByLabel("分析问题");
  await expect(state).toHaveAttribute("data-chat-state", "empty");
  const initial = await form.boundingBox();
  const inputBox = await input.boundingBox();
  expect(inputBox!.height).toBeGreaterThanOrEqual(140);
  expect(initial!.y + initial!.height).toBeLessThan(page.viewportSize()!.height - 80);
  await expect(page.getByRole("button", { name: "发送消息", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: /深度思考|智能搜索/ })).toHaveCount(0);
  const select = page.getByLabel("选择 Chat 主模型");
  await expect(select).toHaveValue("auto");
  await expect(select.locator("option:checked")).toHaveText("Auto");
  await select.selectOption(providerId);
  await input.fill("分析销售趋势");
  await input.press("Shift+Enter");
  await expect(input).toHaveValue("分析销售趋势\n");
  expect(model.requests).toHaveLength(0);
  await input.dispatchEvent("keydown", { key: "Enter", code: "Enter", isComposing: true });
  expect(model.requests).toHaveLength(0);
  await expect(input).toHaveValue("分析销售趋势\n");
  model.holdNext();
  try {
    await input.press("Enter");
    await expect.poll(() => model.requests.length).toBe(1);
    expect(model.requests[0]).toMatchObject({
      tenantId,
      workspaceId,
      question: "分析销售趋势",
      sessionId: null,
      selection: { mode: "fixed", provider_id: providerId },
    });
    expect(model.requests[0]).not.toHaveProperty("history");
    await expect(state).toHaveAttribute("data-chat-state", "started");
    await expect(page.getByRole("button", { name: "停止任务", exact: true })).toBeVisible();
    await expect(page.locator(".analysis-process .analysis-loading-spinner:visible")).toBeVisible();
    const pending = await form.boundingBox();
    expect(pending!.y).toBeGreaterThan(initial!.y);
    expect(pending!.height).toBeLessThan(initial!.height);
    const dock = await page.locator(".analysis-composer-dock").boundingBox();
    expect(page.viewportSize()!.height - (dock!.y + dock!.height)).toBeLessThan(80);
  } finally {
    model.release();
  }
  const answer = page.getByRole("region", { name: "最终回答" });
  await expect(answer.locator(".analysis-markdown")).toHaveAttribute("data-revealing", "false");
  await expect(answer.getByRole("heading", { name: "销售表现", level: 2 })).toBeVisible();
  // 回答生成后保留真实 Run 标识，成员链接不能落到管理员入口。
  const activeRun = await page.locator(".model-chat-turn").first().getAttribute("data-run-id");
  expect(activeRun).toBeTruthy();
  await expect(page.getByRole("link", { name: /上下文洞察/ }).first()).toHaveAttribute(
    "href",
    "/t/yuanshan/w/zongbu/analysis/contextops?run=" + activeRun,
  );
  await expect(answer.getByRole("table").getByRole("cell", { name: "120 元" })).toBeVisible();
  await expect(answer.getByRole("link", { name: "分析说明" })).toHaveAttribute(
    "href",
    "https://example.com/analysis",
  );
  await expect(answer.getByRole("checkbox", { checked: true })).toBeDisabled();
  await expect(answer.locator("strong").first()).toHaveText("120 元");
  await expect(answer.locator("blockquote")).toContainText("按实付金额汇总。");
  await expect(answer.locator("pre code")).toContainText("paid_cent FROM sales;");
  await expect(answer.locator("ol > li")).toHaveCount(55);
  await expect(answer.locator(".analysis-markdown")).toHaveAttribute("data-revealing", "false");
  await expect(answer.locator("#answer-script")).toHaveCount(0);
  await expect(answer.locator('a[href^="javascript:"]')).toHaveCount(0);
  await expect(page.getByRole("button", { name: "停止任务", exact: true })).toHaveCount(0);
  const process = page.locator(".analysis-process-toggle");
  await expect(process).toHaveAttribute("aria-expanded", "false");
  await expect(process.locator(".analysis-loading-spinner")).toHaveCount(0);
  await process.click();
  await expect(process).toHaveAttribute("aria-expanded", "true");
  const toolCards = page.locator('.ui-execution-timeline > [data-kind="tool"]');
  await expect(toolCards.locator(".ui-timeline-text")).toHaveText([
    /比较渠道实付金额/,
    /查询 POS 渠道商品明细/,
  ]);
  await toolCards
    .first()
    .getByRole("button", { name: /比较渠道实付金额/ })
    .click();
  await expect(toolCards.first()).toContainText("返回 2 条记录。");
  await expect(toolCards.first()).toContainText("调用入参");
  await expect(toolCards.first()).toContainText('"paidCent":"12000"');
  await expect(page.locator(".model-chat-turn")).not.toContainText(
    /模型调用|调用信息|调用编号|轮工具调用|channel_query/,
  );
  await expect(page.getByRole("link", { name: /^下载数据 · retail-products-/ })).toBeVisible();
  const history = page.locator(".model-chat-history");
  await expect(page.getByText("我的工作流", { exact: true })).toHaveCount(0);
  await expect(form).toHaveCSS("backdrop-filter", /blur\(16px\)/);
  await expect(history).toHaveCSS("scrollbar-width", "none");
  expect(await history.evaluate((element) => element.scrollHeight > element.clientHeight)).toBe(
    true,
  );
  const docked = await form.boundingBox();
  const historyBounds = await history.boundingBox();
  expect(historyBounds!.y + historyBounds!.height).toBeGreaterThan(docked!.y + 40);
  await history.evaluate((element) => element.scrollTo({ top: 0 }));
  await expect.poll(() => history.evaluate((element) => element.scrollTop)).toBe(0);
  await history.focus();
  await history.press("PageDown");
  await expect.poll(() => history.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
  const afterScroll = await form.boundingBox();
  expect(Math.abs(afterScroll!.y - docked!.y)).toBeLessThan(2);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "新建对话", exact: true }).click();
  await expect(state).toHaveAttribute("data-chat-state", "empty");
  await expect(history).toHaveCount(0);
  await expect(input).toHaveValue("");
  await expect(select).toHaveValue("auto");
});

test("连续的数据库查询分别更新摘要，刷新会话后可查看对应的入参和结果", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.holdNext();
  await page.getByLabel("分析问题").fill("核对付款记录和退款记录");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect.poll(() => fixture.runs.size).toBe(1);
  const toggle = page.locator(".analysis-process-toggle");
  const sql = "SELECT COUNT(*) AS n FROM payments";
  const first = {
    id: "98900000-0000-4000-8000-000000000321",
    revision: 1,
    kind: "tool",
    status: "running",
    title: "查询数据库",
    origin: { kind: "builtin", toolName: "database_query" },
    startedAtMs: 1000,
    display: { policy: "summary" },
    detail: { input: JSON.stringify({ op: "query", sql }) },
  } as const;
  fixture.publishExecution(first);
  await expect(toggle).toContainText(`执行 ${sql}`);
  await expect(toggle).not.toContainText("返回");
  const output = (n: number) =>
    JSON.stringify({ status: "ok", columns: ["n"], rows: [[n]], truncated: false });
  fixture.publishExecution({
    ...first,
    revision: 2,
    endedAtMs: 2000,
    status: "completed",
    detail: { ...first.detail, output: output(128) },
  });
  await expect(toggle).toContainText("返回 1 行 · n=128");
  fixture.publishExecution({
    ...first,
    id: "98900000-0000-4000-8000-000000000322",
    startedAtMs: 2100,
    endedAtMs: 2200,
    status: "completed",
    detail: {
      input: JSON.stringify({ op: "query", sql: "SELECT COUNT(*) AS n FROM refunds" }),
      output: output(3),
    },
  });
  fixture.release();
  await expect(toggle).toContainText("已完成");
  await page.reload();
  await toggle.press("Enter");
  const queries = page.locator('.ui-execution-timeline > [data-kind="tool"]');
  await expect(queries.locator(".ui-timeline-text")).toHaveText([
    /FROM payments.*返回 1 行 · n=128$/,
    /FROM refunds.*返回 1 行 · n=3$/,
  ]);
  await queries.last().getByRole("button").press("Enter");
  await expect(queries.last().getByRole("region", { name: "调用入参" })).toContainText(
    "FROM refunds",
  );
  await expect(queries.last().getByRole("region", { name: "调用结果" })).toContainText(
    '"rows":[[3]]',
  );
});

test("completed answers remain in server history and durable CSV downloads retain server bytes and filename", async ({
  page,
  context,
}) => {
  const model = await enter(page, context);
  const input = page.getByLabel("分析问题");
  await page.getByLabel("选择 Chat 主模型").selectOption(providerId);
  await input.fill("第一问：比较渠道");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(page.locator(".analysis-final-answer")).toHaveCount(1);

  const downloadLink = page.getByRole("link", { name: /^下载数据 · retail-products-/ });
  await expect(downloadLink).toHaveAttribute("download", /^retail-products-[a-f0-9-]{36}\.csv$/);
  await expect(downloadLink).toHaveAttribute("href", /\/analysis\/runs\/[^/]+\/artifacts\/[^?]+\?/);
  // Chromium's native download attribute bypasses Playwright routing. Preserve its contract
  // above, then let the fixture's Content-Disposition deliver the same filename and bytes.
  // The unchanged native link is exercised separately against the real Agent artifact API.
  await downloadLink.evaluate((link) => link.removeAttribute("download"));
  const downloadPromise = page.waitForEvent("download");
  await downloadLink.click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^retail-products-[a-f0-9-]{36}\.csv$/);
  await expect.poll(() => model.artifactDownloads).toBe(1);
  expect(await download.failure()).toBeNull();
  expect(await readFile((await download.path())!, "utf8")).toBe("product,amount\n示例商品,120\n");
  const firstSessionId = new URL(page.url()).searchParams.get("session");
  await page.reload();
  await expect(page.locator(".analysis-final-answer")).toHaveCount(1);

  await input.fill("第二问：继续解释商品贡献");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(page.locator(".analysis-final-answer")).toHaveCount(2);
  expect(model.requests).toHaveLength(2);
  expect(model.requests[1]).toMatchObject({
    question: "第二问：继续解释商品贡献",
    sessionId: firstSessionId,
  });
  expect(model.requests[1]).not.toHaveProperty("history");
  expect(model.histories[1]).toMatchObject([{ question: "第一问：比较渠道" }]);
  expect(model.histories[1][0].answer).toContain("55. 销售分析示例");
});

test("stop keeps unfinished tools uncertain until the canceled terminal confirms cleanup", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.scenario("canceled_confirmed");
  await page.getByLabel("选择 Chat 主模型").selectOption(providerId);
  await page.getByLabel("分析问题").fill("停止这次分析");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  const toolStatus = page.locator(
    '.ui-execution-timeline > [data-kind="tool"] .ui-timeline-status',
  );
  await expect(toolStatus).toHaveText("执行中");

  await page.getByRole("button", { name: "停止任务", exact: true }).click();
  await expect.poll(() => fixture.cancelCount).toBe(1);
  await expect(toolStatus).toHaveText("结果待确认");
  await expect(toolStatus).not.toHaveText("已终止");

  fixture.releaseTerminal();
  await expect(page.locator(".analysis-run-notice")).toContainText("任务已终止");
  await expect(toolStatus).toHaveText("已终止");
});

test("cleanup_unconfirmed leaves unfinished tool cards uncertain", async ({ page, context }) => {
  const fixture = await enter(page, context);
  fixture.scenario("cleanup_unconfirmed");
  await page.getByLabel("选择 Chat 主模型").selectOption(providerId);
  await page.getByLabel("分析问题").fill("触发清理待确认");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  const preparing = page.locator('.ui-execution-timeline > [data-status="preparing"]');
  const process = page.locator(".analysis-process-toggle");
  await expect(process).toContainText("准备工具调用 1");
  await expect(process).toHaveAttribute("aria-expanded", "false");
  const progressSpinner = process.locator(".analysis-loading-spinner");
  await expect(progressSpinner).toBeVisible();
  await process.press("Enter");
  await expect(preparing).toBeVisible();
  fixture.releaseTool();
  await expect(preparing).toHaveCount(0);
  const running = page.locator(
    '.ui-execution-timeline > [data-kind="tool"][data-status="running"]',
  );
  await expect(running).toHaveCount(1);
  await expect(running.locator(".analysis-loading-spinner")).toBeVisible();
  await process.press("Enter");
  await expect(progressSpinner).toBeVisible();
  await expect(page.locator(".analysis-process-toggle")).toContainText("执行中");
  await page.getByRole("button", { name: "停止任务", exact: true }).click();

  await expect(
    page.locator('.ui-execution-timeline > [data-kind="tool"] .ui-timeline-status'),
  ).toHaveText("结果待确认");
  fixture.releaseTerminal();
  await expect(page.locator(".model-chat-turn")).toContainText("执行资源正在核对");
  await expect(page.getByRole("button", { name: "继续任务", exact: true })).toBeDisabled();
  await expect(progressSpinner).toHaveCount(0);
  await expect(
    page.locator('.ui-execution-timeline > [data-kind="tool"] .ui-timeline-status'),
  ).toHaveText("结果待确认");
  await expect(
    page.locator('.ui-execution-timeline > [data-kind="tool"] .ui-timeline-status'),
  ).not.toHaveText("已终止");
});

test("lost active stream reloads blocked Message without resubmitting or reconnecting", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.loseFirstStream();
  await page.getByLabel("分析问题").fill("增量丢失后恢复已提交分析");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect.poll(() => fixture.lostStreamResponses).toBe(1);
  const status = page.getByRole("region", { name: "分析过程" });
  await expect(page.locator(".model-chat-turn")).toContainText(
    "增量记录不可用，请保留当前会话并联系管理员。",
  );
  await expect(status).toContainText("已暂停");
  await expect(status.getByRole("button", { name: "继续任务", exact: true })).toBeDisabled();
  await expect(page.locator(".model-chat-turn")).toHaveCount(1);
  const runId = [...fixture.runs.keys()][0];
  await expect(page.locator(".model-chat-turn")).toHaveAttribute("data-run-id", runId);
  await expect(page.locator(".model-chat-turn")).toContainText("增量丢失后恢复已提交分析");
  await expect(page.locator(".model-chat-turn")).toContainText(
    "已核对 POS 渠道，后续商品分析尚未完成。",
  );
  expect(fixture.snapshotReads).toBeGreaterThanOrEqual(2);
  const process = page.locator(".analysis-process-toggle");
  if ((await process.getAttribute("aria-expanded")) === "false") await process.click();
  await expect(page.locator('.ui-execution-timeline > [data-kind="tool"]')).toHaveCount(1);
  await expect(
    page.locator('.ui-execution-timeline > [data-kind="tool"] .ui-timeline-status'),
  ).toHaveText("成功");
  const reads = fixture.snapshotReads;
  // Move beyond multiple reconnect intervals after blocked history is restored.
  await page.clock.install();
  await page.clock.fastForward(6500);
  await expect(page.locator(".model-chat-turn")).toContainText("增量记录不可用");
  expect(fixture.snapshotReads).toBe(reads);
  expect(fixture.streamRequests).toBe(1);
  expect(fixture.requests).toHaveLength(1);
  expect(fixture.cancelCount).toBe(0);
});

test("model changes keep sending disabled until the persisted context reset completes", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  const input = page.getByLabel("分析问题");
  const select = page.getByLabel("选择 Chat 主模型");
  await input.fill("切换前的分析");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(page.getByRole("region", { name: "最终回答" })).toContainText("销售分析示例");
  await input.fill("切换后保留的草稿");
  let release = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let resets = 0;
  await page.route("**/api/web/v1/analysis/sessions/*/context-reset", async (route) => {
    resets++;
    await gate;
    const body = route.request().postDataJSON();
    const sessionId = new URL(route.request().url()).pathname.split("/").at(-2);
    await route.fulfill({
      headers: { "X-Compass-View-Revision": fixture.revision, "Cache-Control": "no-store" },
      json: {
        runId: null,
        sessionId,
        version: body.expectedVersion + 1,
        status: "active",
        code: null,
      },
    });
  });
  page.once("dialog", (dialog) => dialog.accept());
  try {
    await select.selectOption(providerId);
    await expect.poll(() => resets).toBe(1);
    await expect(select).toBeDisabled();
    await expect(input).toBeDisabled();
    await expect(page.getByRole("button", { name: "发送消息", exact: true })).toHaveCount(0);
    expect(fixture.requests).toHaveLength(1);
  } finally {
    release();
  }
  await expect(select).toHaveValue(providerId);
  await expect(input).toHaveValue("切换后保留的草稿");
  await expect(page.getByRole("button", { name: "发送消息", exact: true })).toBeEnabled();
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect.poll(() => fixture.requests.length).toBe(2);
  expect(fixture.requests[1]).toMatchObject({
    selection: { mode: "fixed", provider_id: providerId },
  });
});

test("cancel retries a conflicting version from Message and terminates the original run", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.scenario("cancel_conflict");
  await page.getByLabel("分析问题").fill("状态更新期间停止任务");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(
    page.locator('.ui-execution-timeline > [data-kind="tool"] .ui-timeline-status'),
  ).toHaveText("执行中");
  const originalRun = await page.locator(".model-chat-turn").getAttribute("data-run-id");
  const beforeReads = fixture.snapshotReads;
  await page.getByRole("button", { name: "停止任务", exact: true }).click();
  await expect.poll(() => fixture.cancelCount).toBe(2);
  expect(fixture.snapshotReads).toBeGreaterThan(beforeReads);
  expect(fixture.controls.map((control) => control.runId)).toEqual([originalRun, originalRun]);
  expect(fixture.controls.map((control) => control.body.expectedVersion)).toEqual([1, 2]);
  expect(fixture.controls[0].body.requestId).not.toBe(fixture.controls[1].body.requestId);
  fixture.releaseTerminal();
  await expect(page.locator(".analysis-run-notice")).toContainText("任务已终止");
  await expect(
    page.locator('.ui-execution-timeline > [data-kind="tool"] .ui-timeline-status'),
  ).toHaveText("已终止");
  expect(fixture.requests).toHaveLength(1);
  await page.reload();
  await expect(page.locator(".model-chat-turn")).toHaveAttribute("data-run-id", originalRun!);
  await expect(page.locator(".analysis-run-notice")).toContainText("任务已终止");
});

test("saved and expired workflow cards restore their persisted state after refresh", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  const send = async (question: string) => {
    await page.getByLabel("分析问题").fill(question);
    await page.getByRole("button", { name: "发送消息", exact: true }).click();
    await expect(page.getByRole("region", { name: "最终回答" })).toContainText("销售分析示例");
  };
  const card = page.getByRole("region", { name: "保存工作流", exact: true });
  await send("恢复已保存的工作流");
  fixture.publishWorkflow("saved", "每周渠道核对 · 自定义名称");
  await page.reload();
  await expect(card.getByRole("status")).toContainText("已保存「每周渠道核对 · 自定义名称」");
  await expect(card.getByRole("button", { name: "查看工作流详情" })).toHaveCount(0);
  expect(fixture.workflowReads).toBe(0);

  await page.getByRole("button", { name: "新建对话", exact: true }).click();
  await send("恢复已到期的保存邀请");
  fixture.publishWorkflow("offered", "过期草稿", {
    expiresAt: new Date(Date.now() - 60_000).toISOString(),
  });
  await page.reload();
  await expect(card.getByRole("status")).toHaveText("保存邀请已失效，分析结果与编排脚本已保留。");
  await expect(card.getByRole("button")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "最终回答" })).toContainText("销售分析示例");

  await page.getByRole("button", { name: "新建对话", exact: true }).click();
  await send("服务端已过期的保存邀请");
  fixture.publishWorkflow("offered", "旧保存邀请", { unavailable: true });
  await page.reload();
  await card.getByRole("button", { name: "查看工作流详情" }).click();
  await expect(card.getByRole("alert")).toHaveText("保存邀请已失效，请重新运行分析。");
  expect(fixture.workflowReads).toBe(1);
  expect(fixture.workflowConfirmations).toBe(0);
  expect(fixture.requests).toHaveLength(3);
});

test("dynamic workflow save offer displays the script and function arguments", async ({
  page,
  context,
}) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const fixture = await enter(page, context);
  await page.getByRole("button", { name: "对比渠道实付并保存", exact: true }).click();
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(page.getByRole("region", { name: "最终回答" })).toBeVisible();
  const source = 'return await agent("sub_agent", { prompt: args.window });';
  fixture.publishWorkflow("offered", "渠道复盘", {
    definition: {
      entryContract: "agent_workflow@1",
      description: "比较输入日期范围内的渠道",
      parameters: { type: "object", properties: { window: { type: "string" } } },
      args: { window: "2025-11-17" },
      scriptSource: source,
    },
  });
  await page.reload();
  const card = page.getByRole("region", { name: "保存工作流", exact: true });
  await card.getByRole("button", { name: "查看工作流详情" }).press("Enter");
  await expect(card.getByLabel("工作流名称")).toBeFocused();
  await expect(card.getByText(source, { exact: true })).toBeVisible();
  await card.locator("summary").filter({ hasText: "查看工具参数" }).press("Enter");
  await expect(card.getByRole("region", { name: "试跑入参" })).toContainText("2025-11-17");
  await expect(card.getByRole("region", { name: "函数参数契约" })).toContainText("window");
  await expectNoOverflow(page);
});

test("the Workflow page preserves viewing and export of retired assets", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  const asset = {
    assetId: "98700000-0000-4000-8000-000000000004",
    name: "门店每周复盘",
    status: "active",
    definitionVersion: 1,
    entryContract: "channel_attribution@1",
    metadataRevision: 1,
  };
  await page.route("**/api/web/v1/analysis/workflows**", async (route) => {
    const url = new URL(route.request().url());
    const headers = { "X-Compass-View-Revision": fixture.revision, "Cache-Control": "no-store" };
    await route.fulfill({
      headers,
      json: url.pathname.endsWith(asset.assetId)
        ? { ...asset, scriptSource: "return await parallel([]);" }
        : { items: [asset], nextCursor: null },
    });
  });
  await page.goto(`/t/${tenantId}/w/${workspaceId}/plugins/workflows`);
  await page.getByRole("button", { name: /门店每周复盘 · v1 · 已启用/ }).click();
  await expect(page.getByRole("heading", { name: asset.name, exact: true })).toBeFocused();
  await expect(page.getByText(/当前保留查看和导出/)).toBeVisible();
  await expect(page.getByRole("button", { name: "使用", exact: true })).toHaveCount(0);
  const downloadEvent = page.waitForEvent("download");
  const exportButton = page.getByRole("button", { name: "导出脚本" });
  await exportButton.focus();
  await exportButton.press("Enter");
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe(`workflow-${asset.assetId}.js`);
  expect(await readFile((await download.path())!, "utf8")).toBe("return await parallel([]);");
  expect(fixture.requests).toHaveLength(0);
});

test("deletes a workflow after confirmation and keeps the list in sync", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  const asset = {
    assetId: "98700000-0000-4000-8000-000000000004",
    name: "门店每周复盘",
    status: "disabled",
    definitionVersion: 1,
    entryContract: "agent_workflow@1",
    metadataRevision: 2,
  };
  let deleteRequests = 0;
  let deleted = false;
  await page.route("**/api/web/v1/analysis/workflows**", async (route) => {
    const request = route.request();
    const headers = { "X-Compass-View-Revision": fixture.revision, "Cache-Control": "no-store" };
    if (request.method() === "DELETE") {
      expect(request.postDataJSON()).toEqual({ metadataRevision: 2 });
      deleteRequests += 1;
      if (deleteRequests === 1) {
        return route.fulfill({ status: 503, headers, json: { error: { message: "请重试。" } } });
      }
      deleted = true;
      return route.fulfill({ status: 204, headers });
    }
    return route.fulfill({
      headers,
      json: new URL(request.url()).pathname.endsWith(asset.assetId)
        ? asset
        : { items: deleted ? [] : [asset], nextCursor: null },
    });
  });
  await page.goto(`/t/${tenantId}/w/${workspaceId}/plugins/workflows`);
  const row = page.getByRole("button", { name: /门店每周复盘 · v1 · 已停用/ });
  await row.press("Enter");
  const remove = page.getByRole("button", { name: "删除", exact: true });
  await remove.press("Enter");
  const dialog = page.getByRole("dialog", { name: "删除工作流" });
  const cancel = dialog.getByRole("button", { name: "取消" });
  await expect(cancel).toBeFocused();
  await cancel.press("Escape");
  await expect(remove).toBeFocused();
  expect(deleteRequests).toBe(0);

  await page.setViewportSize({ width: 390, height: 820 });
  await remove.press("Enter");
  await expect(dialog).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
    true,
  );
  const bounds = (await dialog.boundingBox())!;
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(390);
  const confirm = dialog.getByRole("button", { name: "确认删除" });
  await confirm.click();
  await expect(dialog.getByRole("alert")).toHaveText("请重试。");
  await expect(dialog).toBeVisible();
  await confirm.click();
  await expect(dialog).toBeHidden();
  await expect(row).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "已保存工作流" })).toBeFocused();
  await expect(page.getByText("工作流已删除。", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText("还没有保存的工作流。", { exact: true })).toBeVisible();
});

test("cancel racing completion reads the committed result from Message and preserves the original run", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.scenario("already_terminal_completed");
  await page.getByLabel("选择 Chat 主模型").selectOption(providerId);
  await page.getByLabel("分析问题").fill("完成态竞态");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(page.locator('.ui-execution-timeline > [data-kind="tool"]')).toHaveCount(1);
  await page.getByRole("button", { name: "停止任务", exact: true }).click();

  await expect(page.locator(".analysis-final-answer")).toContainText("已持久保存的完整回答。");
  const processToggle = page.locator(".analysis-process-toggle");
  await expect(processToggle).toHaveAttribute("aria-expanded", "false");
  expect(fixture.cancelCount).toBe(1);
  expect(fixture.requests).toHaveLength(1);
  expect(fixture.controls[0].body).toMatchObject({ expectedVersion: 1 });
  await page.reload();
  await expect(page.locator(".analysis-final-answer")).toHaveCount(1);
  await expect(page.getByRole("region", { name: "分析过程" })).toContainText("已完成");
});

test("broken stream and unavailable Message withhold unconfirmed content until history reload recovers it", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.scenario("already_terminal_disconnected");
  await page.getByLabel("选择 Chat 主模型").selectOption(providerId);
  await page.getByLabel("分析问题").fill("终态结果流断开");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(page.locator('.ui-execution-timeline > [data-kind="tool"]')).toHaveCount(1);
  await page.getByRole("button", { name: "停止任务", exact: true }).click();

  await expect(page.locator("section[data-chat-state]").getByRole("alert")).toContainText(
    "会话读取暂时不可用",
  );
  await expect(page.locator(".analysis-final-answer")).toHaveCount(0);
  await expect(page.getByRole("link", { name: /^下载数据/ })).toHaveCount(0);
  fixture.releaseTerminal();
  await expect(page.getByRole("button", { name: "重新加载会话", exact: true })).toHaveCount(0);
  await expect(page.locator(".analysis-error-toast")).toHaveCount(0, { timeout: 7000 });
  await page.reload();
  await expect(page.locator(".analysis-final-answer")).toContainText("已持久保存的完整回答。");
  expect(fixture.requests).toHaveLength(1);
  expect(fixture.cancelCount).toBe(1);
});

test("stream completion collapses the process and returns focus from a tool to its disclosure", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.scenario("canceled_confirmed");
  await page.getByLabel("分析问题").fill("完成后返回过程焦点");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  const toggle = page.locator(".analysis-process-toggle");
  await toggle.press("Enter");
  const summary = page.locator('.ui-execution-timeline > [data-kind="tool"] .ui-timeline-row');
  await summary.focus();
  await expect(summary).toBeFocused();
  fixture.finishInteractive();
  await expect(page.locator(".analysis-final-answer")).toContainText("已持久保存的完整回答。");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).toBeFocused();
});

test("leaving a running session keeps background execution and restores its result without cancellation", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.holdNext();
  await page.getByLabel("分析问题").fill("在后台继续分析");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(page.locator("section[data-chat-state]")).toHaveAttribute(
    "data-chat-state",
    "started",
  );
  const originalUrl = page.url();
  await page.getByRole("button", { name: "新建对话", exact: true }).click();
  await expect(page.locator("section[data-chat-state]")).toHaveAttribute(
    "data-chat-state",
    "empty",
  );
  expect(fixture.cancelCount).toBe(0);
  fixture.release();
  await page.goto(originalUrl);
  await expect(page.getByRole("region", { name: "最终回答" }).locator("ol > li")).toHaveCount(55);
  await expect(page.locator(".analysis-markdown")).toHaveAttribute("data-revealing", "false");
  expect(fixture.requests).toHaveLength(1);
  expect(fixture.cancelCount).toBe(0);
});

test("attachment rail accepts ten local files, scrolls in one row, removes and reselects without sending files", async ({
  page,
  context,
}) => {
  const model = await enter(page, context);
  await page.getByLabel("选择 Chat 主模型").selectOption(providerId);
  await page.getByLabel("分析问题").fill("查看附件");
  const chooser = page.locator("input[type=file]");
  await chooser.setInputFiles(Array.from({ length: 11 }, (_, index) => file(index + 1)));
  const cards = page.locator(".composer-attachment");
  await expect(cards).toHaveCount(10);
  await expect(page.locator(".analysis-composer-dock").getByRole("alert")).toContainText("10");
  await expect(page.locator(".analysis-composer-dock")).toContainText("暂不支持");
  const rail = page.locator(".composer-attachment-list");
  const positions = await cards.evaluateAll((elements) =>
    elements.map((element) => element.getBoundingClientRect().y),
  );
  expect(Math.max(...positions) - Math.min(...positions)).toBeLessThan(2);
  const arrows = page.locator(".composer-attachment-scroll");
  await expect(arrows).toHaveCount(2);
  await expect(arrows.first()).toBeDisabled();
  await expect(arrows.last()).toBeEnabled();
  await arrows.last().click();
  await expect.poll(() => rail.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
  async function scrollToEdge(direction: -1 | 1) {
    for (let index = 0; index < 12; index++) {
      const { left, end } = await rail.evaluate((element) => ({
        left: element.scrollLeft,
        end: element.scrollWidth - element.clientWidth,
      }));
      if (direction === 1 ? left >= end - 1 : left <= 1) return;
      const arrow = direction === 1 ? arrows.last() : arrows.first();
      await expect(arrow).toBeEnabled();
      await arrow.click();
      await expect.poll(() => rail.evaluate((element) => element.scrollLeft)).not.toBe(left);
    }
    throw new Error("Attachment rail did not reach its edge");
  }
  await scrollToEdge(1);
  await expect(arrows.last()).toBeDisabled();
  await expect(arrows.first()).toBeEnabled();
  await scrollToEdge(-1);
  await expect(arrows.first()).toBeDisabled();
  const send = page.getByRole("button", { name: "发送消息", exact: true });
  if (await send.isEnabled()) await send.click();
  expect(model.requests).toHaveLength(0);
  await cards.first().getByRole("button").click();
  await expect(cards).toHaveCount(9);
  await chooser.setInputFiles(file(1));
  await expect(cards).toHaveCount(10);
  while (await cards.count()) await cards.first().getByRole("button").click();
  await expect(cards).toHaveCount(0);
  await expect(send).toBeEnabled();
  await send.click();
  await expect(page.locator(".model-chat-history")).toContainText("销售分析示例");
  expect(model.requests).toHaveLength(1);
  expect(model.requests[0]).not.toHaveProperty("attachments");
  await chooser.setInputFiles(file(1));
  await cards.first().getByRole("button").click();
  await page.getByLabel("分析问题").fill("尚未发送的补充问题");
  const navigationDialog = page.waitForEvent("dialog");
  const navigating = page.getByRole("link", { name: "报告空间", exact: true }).click();
  const confirmation = await navigationDialog;
  expect(confirmation.type()).toBe("confirm");
  expect(confirmation.message()).toContain("离开");
  await confirmation.dismiss();
  await navigating;
  await expect(page.locator(".model-chat-history")).toContainText("销售分析示例");
  await chooser.setInputFiles(file(1));
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "新建对话", exact: true }).click();
  await expect(cards).toHaveCount(0);
  await expect(page.locator("section[data-chat-state]")).toHaveAttribute(
    "data-chat-state",
    "empty",
  );
  await chooser.setInputFiles(file(1));
  await expect(cards).toHaveCount(1);
});

for (const width of [375, 768, 1440]) {
  test(`composer fits ${width}px with centered, attached and docked states`, async ({
    page,
    context,
  }) => {
    await page.setViewportSize({ width, height: width === 375 ? 812 : 1000 });
    await enter(page, context);
    await expectNoOverflow(page);
    const select = page.getByLabel("选择 Chat 主模型");
    const attach = page.getByRole("button", { name: "添加附件", exact: true });
    const send = page.getByRole("button", { name: "发送消息", exact: true });
    const selectBox = await select.boundingBox();
    const attachBox = await attach.boundingBox();
    const sendBox = await send.boundingBox();
    const main = await page.locator(".analysis-main").boundingBox();
    const composer = await page.locator(".analysis-composer").boundingBox();
    expect(composer!.y + composer!.height - (sendBox!.y + sendBox!.height)).toBeLessThanOrEqual(11);
    expect(main!.width - composer!.width).toBeLessThanOrEqual(54);
    await expect(page.locator(".analysis-welcome")).toHaveCSS("scrollbar-width", "none");
    expect(selectBox!.x).toBeLessThan(attachBox!.x);
    expect(attachBox!.x).toBeLessThan(sendBox!.x);
    expect(Math.abs(selectBox!.y - sendBox!.y)).toBeLessThan(14);
    await page.screenshot({
      path: `../../work/lesson-19/composer-empty-${width}.png`,
      fullPage: true,
    });
    await page
      .locator("input[type=file]")
      .setInputFiles(Array.from({ length: 10 }, (_, index) => file(index + 1)));
    await expect(page.locator(".composer-attachment")).toHaveCount(10);
    await expectNoOverflow(page);
    await page.screenshot({
      path: `../../work/lesson-19/composer-attachments-${width}.png`,
      fullPage: true,
    });
    const cards = page.locator(".composer-attachment");
    while (await cards.count()) await cards.first().getByRole("button").click();
    await select.selectOption(providerId);
    await page.getByLabel("分析问题").fill("分析本月销售趋势");
    await send.click();
    const answer = page.getByRole("region", { name: "最终回答" });
    await expect(answer.locator("ol > li")).toHaveCount(55);
    await expectNoOverflow(page);
    if (width === 375) {
      for (const content of [
        answer.getByRole("region", { name: "数据表格" }),
        answer.locator("pre"),
      ]) {
        expect(await content.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(
          true,
        );
      }
    }
    const dock = await page.locator(".analysis-composer-dock").boundingBox();
    expect(main!.width - dock!.width).toBeLessThanOrEqual(48);
    expect(page.viewportSize()!.height - (dock!.y + dock!.height)).toBeLessThan(90);
    await page.screenshot({
      path: `../../work/lesson-19/composer-started-${width}.png`,
      fullPage: true,
    });
  });
}

test("docked composer keeps attachment removal and send reachable in short mobile viewports", async ({
  page,
  context,
}) => {
  await page.setViewportSize({ width: 375, height: 350 });
  const model = await enter(page, context);
  await page.getByLabel("选择 Chat 主模型").selectOption(providerId);
  await page.getByLabel("分析问题").fill("分析销售趋势");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect(page.locator(".model-chat-history")).toContainText("销售分析示例");
  await page.getByLabel("分析问题").fill("查看所选附件");
  await page
    .locator("input[type=file]")
    .setInputFiles(Array.from({ length: 10 }, (_, index) => file(index + 1)));
  for (const height of [300, 350]) {
    await page.setViewportSize({ width: 375, height });
    const dock = page.locator(".analysis-composer-dock");
    const dockBox = await dock.boundingBox();
    const welcomeBox = await page.locator(".analysis-welcome").boundingBox();
    const mainBox = await page.getByRole("main").boundingBox();
    expect(dockBox!.y + dockBox!.height).toBeLessThanOrEqual(
      welcomeBox!.y + welcomeBox!.height + 1,
    );
    expect(dockBox!.y + dockBox!.height).toBeLessThanOrEqual(mainBox!.y + mainBox!.height + 1);
    const send = page.getByRole("button", { name: "发送消息", exact: true });
    await send.scrollIntoViewIfNeeded();
    const sendBox = await send.boundingBox();
    expect(sendBox!.y).toBeGreaterThanOrEqual(0);
    expect(sendBox!.y + sendBox!.height).toBeLessThanOrEqual(height + 1);
    if (await send.isEnabled()) await send.click();
    expect(model.requests).toHaveLength(1);
    const remove = page.locator(".composer-attachment").first().getByRole("button");
    await remove.scrollIntoViewIfNeeded();
    const removeBox = await remove.boundingBox();
    expect(removeBox!.y).toBeGreaterThanOrEqual(0);
    expect(removeBox!.y + removeBox!.height).toBeLessThanOrEqual(height + 1);
    await remove.click();
    await expect(page.locator(".composer-attachment")).toHaveCount(height === 300 ? 9 : 8);
    const notice = page.locator(".composer-attachment-notice");
    await notice.scrollIntoViewIfNeeded();
    const noticeBox = await notice.boundingBox();
    const visibleDockBox = await dock.boundingBox();
    expect(noticeBox!.y).toBeGreaterThanOrEqual(visibleDockBox!.y - 1);
    expect(noticeBox!.y + noticeBox!.height).toBeLessThanOrEqual(
      visibleDockBox!.y + visibleDockBox!.height + 1,
    );
    expect(noticeBox!.y + noticeBox!.height).toBeLessThanOrEqual(height + 1);
    await expectNoOverflow(page);
    await page.screenshot({
      path: `../../work/lesson-19/composer-started-short-${height}.png`,
      fullPage: true,
    });
  }
});

test("planned Retail preset updates only the dock and hides completed tasks", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  await page.emulateMedia({ reducedMotion: "reduce" });
  fixture.scenario("plan");

  const input = page.getByRole("textbox", { name: "分析问题" });
  await page.getByRole("button", { name: "先列计划 · 渠道与商品诊断" }).click();
  await expect(input).toHaveValue(/^比较 2025-11-17/);
  await expect(page.getByRole("checkbox", { name: "先列计划" })).toBeChecked();
  await expect(page.getByLabel("选择 Chat 主模型")).toHaveValue("auto");
  await page.getByRole("button", { name: "发送消息" }).click();
  await expect.poll(() => fixture.requests[0]?.constraints).toEqual({ plan: "required" });
  const panel = page.getByRole("region", { name: "分析计划" });
  const disclosure = panel.getByRole("button");
  const list = panel.getByRole("list", { name: "计划事项" });
  const composer = page.locator(".analysis-composer");
  const ring = panel.locator(".analysis-todo-ring-progress");
  await expect(disclosure).toHaveAttribute("aria-expanded", "false");
  await expect(disclosure).toHaveText("第 1 / 2 步·比较渠道实付金额");
  await expect(ring).toHaveAttribute("stroke-dashoffset", "1");
  await expect(list).toBeHidden();
  await expect(page.locator(".analysis-todo + .analysis-composer-dock")).toBeVisible();
  const composerBox = await composer.boundingBox();

  await disclosure.hover();
  await expect(disclosure).toHaveAttribute("aria-expanded", "true");
  await expect(list.getByRole("listitem")).toHaveCount(2);
  await expect(list.getByText("待处理", { exact: true })).toBeVisible();
  await expect(
    list.locator('[aria-current="step"]').getByText("进行中", { exact: true }),
  ).toBeVisible();
  await expect(list.locator('[aria-current="step"]')).toHaveCSS("animation-name", "none");
  expect((await list.boundingBox())!.y).toBeLessThan((await disclosure.boundingBox())!.y);
  expect(await composer.boundingBox()).toEqual(composerBox);
  await list.hover();
  await expect(list).toBeVisible();
  await page.getByRole("button", { name: "新建对话" }).hover();
  await expect(disclosure).toHaveAttribute("aria-expanded", "false");
  await expect(list).toBeHidden();

  await disclosure.focus();
  await page.keyboard.press("Enter");
  await expect(list).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(list).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(disclosure).toBeFocused();
  await expect(list).toBeHidden();

  fixture.advancePlan();
  await expect(disclosure).toHaveText("第 2 / 2 步·分析商品贡献");
  await expect(ring).toHaveAttribute("stroke-dashoffset", "0.5");
  await expect(list).toBeHidden();
  await page.setViewportSize({ width: 390, height: 520 });
  await disclosure.click();
  await expect(list.getByRole("listitem")).toHaveCount(2);
  await expect(list.locator('[data-status="verified"] .analysis-todo-label')).toHaveCSS(
    "text-decoration-line",
    "line-through",
  );
  await expect(list.locator('[aria-current="step"]')).toContainText("分析商品贡献");
  await expectNoOverflow(page);
  expect((await list.boundingBox())!.y).toBeGreaterThanOrEqual(0);
  await page.setViewportSize({ width: 667, height: 320 });
  const shortListBox = (await list.boundingBox())!;
  expect(shortListBox.y).toBeGreaterThan((await disclosure.boundingBox())!.y);
  expect(shortListBox.y + shortListBox.height).toBeLessThanOrEqual(320);
  await disclosure.click();
  await expect(list).toBeHidden();
  await expect(page.locator(".model-chat-turn")).not.toContainText("分析商品贡献");

  fixture.finishPlan();
  await expect(panel.getByRole("status")).toContainText("计划已完成");
  await expect(page.getByLabel("最终回答")).toContainText("已核对两周渠道变化与商品贡献。");
  await expect(panel).toBeHidden();
});

for (const [label, field, initial, edited, constraints] of [
  ["最多两轮 · 渠道与商品诊断", "最多轮次", "2", "3", { plan: "required", maxSteps: 3 }],
  ["5 秒超时 · 渠道与商品诊断", "时限（秒）", "5", "8", { timeoutSeconds: 8 }],
] as const) {
  test(`${label} sends the edited question and constraints`, async ({ page, context }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const fixture = await enter(page, context);
    const preset = page.getByRole("button", { name: label });
    await preset.focus();
    await page.keyboard.press("Enter");
    const control = page.getByRole("spinbutton", { name: field });
    await expect(control).toHaveValue(initial);
    await control.fill(edited);
    await page.getByRole("textbox", { name: "分析问题" }).fill("对比渠道数据并解释变化");
    await expectNoOverflow(page);
    await page.getByRole("button", { name: "发送消息" }).click();
    await expect
      .poll(() => fixture.requests[0])
      .toMatchObject({
        question: "对比渠道数据并解释变化",
        constraints,
      });
  });
}

for (const width of [1440, 390]) {
  test(`generic examples send ordinary questions with keyboard at ${width}px`, async ({
    page,
    context,
  }) => {
    await page.setViewportSize({ width, height: 1000 });
    const fixture = await enter(page, context);
    const example = page.getByRole("button", {
      name: width === 1440 ? "对比渠道实付并保存" : "换两周对比渠道实付",
      exact: true,
    });
    await example.focus();
    await example.press("Enter");
    const input = page.getByLabel("分析问题");
    await expect(input).toBeFocused();
    const question = await input.inputValue();
    await expectNoOverflow(page);
    await input.press("Enter");
    await expect.poll(() => fixture.requests.length).toBe(1);
    expect(fixture.requests[0]).toMatchObject({ question, sessionId: null });
    expect(fixture.requests[0]).not.toHaveProperty("showcase");
    expect(fixture.requests[0]).not.toHaveProperty("workflowAssetRef");
    expect(fixture.requests[0]).not.toHaveProperty("constraints.verification");
    await expect(page.getByRole("region", { name: "最终回答" })).toBeVisible();
    await page.screenshot({ path: `../../work/978-composer-${width}.png`, fullPage: true });
    await expectNoOverflow(page);
  });
}

function inventoryBranch() {
  const id = "98900000-0000-4000-8000-000000000421";
  const childRunId = "98900000-0000-4000-8000-000000000422";
  const root = {
    id,
    revision: 1,
    kind: "subagent",
    status: "running",
    title: "库存核对",
    subagent: { name: "库存核对", childRunId },
    startedAtMs: 1000,
    display: { policy: "summary" },
  } as const;
  const detail = {
    id: "98900000-0000-4000-8000-000000000423",
    revision: 1,
    parentId: id,
    kind: "tool",
    title: "读取库存明细",
    status: "completed",
    startedAtMs: 1100,
    endedAtMs: 1200,
    display: { policy: "summary" },
    summary: "授权摘要",
  };
  return { id, childRunId, root, detail };
}

test("长任务可暂停，子任务下钻在撤权后清除详情", async ({ page, context }) => {
  const fixture = await enter(page, context);
  const headers = { "X-Compass-View-Revision": fixture.revision, "Cache-Control": "no-store" };
  const { id, childRunId, root, detail } = inventoryBranch();
  let paused = false,
    denied = false;
  await page.route("**/analysis/sessions/*/goal**", (route) => {
    if (route.request().method() === "POST") {
      expect(route.request().postDataJSON()).toMatchObject({
        action: "pause",
        expectedRevision: 1,
      });
      paused = true;
    }
    return route.fulfill({
      headers,
      json: {
        runId: [...fixture.runs.keys()][0],
        automatic: false,
        goal: {
          goalId: id,
          revision: paused ? 2 : 1,
          status: paused ? "paused" : "active",
          contract: {
            objective: "月度经营分析",
            acceptance: [{ id: "a1", text: "核对库存" }],
            constraints: ["只看华东"],
          },
          usage: {
            rounds: 1,
            tokens: 3000,
            costMicrousd: 10000,
            overrun: false,
            tokensPct: 25,
            costPct: 2,
          },
          budget: { maxRounds: 3, tokens: 12000, costMicrousd: 500000 },
          satisfied: [],
          todos: ["复核销售"],
          counts: { openTodos: 1, conflicts: 0, stale: 0, reusedCalls: 1 },
        },
      },
    });
  });
  await page.route("**/analysis/runs/*/children/*", (route) =>
    denied
      ? route.fulfill({
          headers,
          status: 404,
          json: { error: { code: "not_found", message: "无权限" } },
        })
      : route.fulfill({
          headers,
          json: {
            runId: [...fixture.runs.keys()][0],
            childRunId,
            seq: "1-0",
            nodes: [root, detail],
          },
        }),
  );
  fixture.holdNext();
  await page.getByLabel("分析问题").fill("开展月度经营分析");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect.poll(() => fixture.runs.size).toBe(1);
  fixture.publishExecution(root);
  const panel = page.getByRole("region", { name: "长任务目标" });
  await panel.locator("summary").click();
  await expect(panel).toContainText("只看华东");
  const toggle = page.locator(".analysis-process-toggle");
  if ((await toggle.getAttribute("aria-expanded")) === "false") await toggle.click();
  const child = page.locator('[data-kind="subagent"] > button');
  await child.click();
  await expect(page.locator(".analysis-child-trace")).toContainText("读取库存明细");
  denied = true;
  await expect(page.getByText("此执行过程不可访问")).toBeVisible();
  await expect(page.getByText("读取库存明细")).toHaveCount(0);
  await panel.getByRole("button", { name: "暂停目标" }).click();
  await expect(panel.locator("summary")).toContainText("已暂停");
  fixture.release();
});

test("子任务分别完成和失败，详情重试与父回答折叠互不影响", async ({ page, context }) => {
  const fixture = await enter(page, context);
  const headers = { "X-Compass-View-Revision": fixture.revision, "Cache-Control": "no-store" };
  const { childRunId, root, detail } = inventoryBranch();
  const peer = {
    ...root,
    id: "98900000-0000-4000-8000-000000000424",
    title: "转化核对",
    subagent: { name: "转化核对", childRunId: "98900000-0000-4000-8000-000000000425" },
    startedAtMs: 1001,
  };
  const peerDetail = {
    ...detail,
    id: "98900000-0000-4000-8000-000000000426",
    parentId: peer.id,
    title: "读取转化数据",
    summary: "流量来源异常",
  };
  type Execution = Parameters<typeof fixture.publishExecution>[0];
  let stock: Execution = root,
    conv: Execution = peer;
  let transient = true;
  await page.route("**/analysis/runs/*/children/*", (route) => {
    // 开发模式可重复挂载组件。保持故障直到用户重试，避免请求次数影响结果。
    if (transient) {
      return route.fulfill({
        headers,
        status: 503,
        json: { error: { code: "unavailable", message: "临时错误" } },
      });
    }
    const own = route.request().url().includes(childRunId);
    const nodes = own ? [stock, detail] : [conv, peerDetail];
    return route.fulfill({
      headers,
      json: {
        runId: [...fixture.runs.keys()][0],
        childRunId: own ? childRunId : peer.subagent.childRunId,
        seq: "1-0",
        nodes,
      },
    });
  });
  fixture.holdNext();
  await page.getByLabel("分析问题").fill("月度经营分析");
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect.poll(() => fixture.runs.size).toBe(1);
  fixture.publishExecution(root);
  fixture.publishExecution(peer);
  const toggle = page.locator(".analysis-process-toggle");
  if ((await toggle.getAttribute("aria-expanded")) === "false") await toggle.press("Enter");
  const entries = page.locator('[data-kind="subagent"] > button');
  await expect(entries).toHaveCount(2);
  const stockButton = entries.filter({ hasText: "库存核对" });
  const peerButton = entries.filter({ hasText: "转化核对" });
  await stockButton.focus();
  await stockButton.press("Enter");
  await expect(stockButton).toBeFocused();
  await expect(page.getByText("暂时无法加载执行过程")).toBeVisible();
  transient = false;
  await page.getByRole("button", { name: "重试", exact: true }).click();
  const rows = page.locator(".analysis-child-trace");
  await expect(rows).toContainText("读取库存明细");
  await expect(rows).not.toContainText("读取转化数据");
  stock = { ...root, revision: 2, status: "completed", endedAtMs: 1300, summary: "已核对缺货商品" };
  conv = { ...peer, revision: 2, status: "failed", endedAtMs: 1400, summary: "流量来源异常" };
  fixture.publishExecution(stock);
  await expect(stockButton).toContainText("成功");
  await expect(stockButton).toContainText("已核对缺货商品");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  fixture.publishExecution(conv);
  await expect(peerButton).toContainText("失败");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  fixture.release();
  await expect(page.getByRole("region", { name: "最终回答" })).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.press("Enter");
  await expect(peerButton).toContainText("流量来源异常");
  if ((await peerButton.getAttribute("aria-expanded")) !== "true") await peerButton.press("Space");
  // 两个卡片都可能处于展开状态，分别验证归属和兄弟隔离。
  const conversionRows = peerButton.locator("..").locator(".analysis-child-trace");
  await expect(conversionRows).toContainText("读取转化数据");
  await expect(conversionRows).not.toContainText("读取库存明细");
  await expect(stockButton.locator("..")).not.toContainText("读取转化数据");
});

test("父流断线后按游标去重，撤权后清空原子任务详情", async ({ page, context }) => {
  // 只允许连接同一台机器的专用假上游，不修改常规 E2E 的 Agent 目标。
  const port = Number(process.env.WEB_TEST_AGENT_PORT);
  test.skip(!port, "需要隔离的 WEB_TEST_AGENT_PORT");
  expect(process.env.AGENT_API_URL).toBe("http://127.0.0.1:" + port);
  expect(process.env.COMPASS_AGENT_SERVICE_TOKEN, "需要临时 BFF 测试令牌").toBeTruthy();
  test.setTimeout(90000);
  const { createServer } = await import("node:http");
  const { EventEmitter } = await import("node:events");
  const { randomUUID } = await import("node:crypto");
  const fixture = await enter(page, context);
  type Execution = Parameters<typeof fixture.publishExecution>[0];
  const { root, childRunId, detail } = inventoryBranch();
  const inventory: Execution = {
    ...detail,
    kind: "tool",
    status: "completed",
    display: { policy: "summary" },
  };
  const revised: Execution = { ...inventory, revision: 2, title: "库存更新已授权" };
  const peer: Execution = {
    ...root,
    id: randomUUID(),
    title: "转化核对",
    subagent: { name: "转化核对", childRunId: randomUUID() },
  };
  const other: Execution = {
    ...inventory,
    id: randomUUID(),
    parentId: peer.id,
    title: "转化分支专属内容",
  };
  let allowed = true;
  let latest = inventory;
  const cursors: string[] = [];
  const delivered: string[] = [];
  const children: number[] = [];
  let connection: import("node:http").ServerResponse | undefined;
  const wrong = randomUUID();

  // 同源请求穿过真实 BFF。用本地上游掌控事件顺序和 socket 断开时机。
  await page.route("**/analysis/runs/*/events?**", (route) => route.continue());
  await page.route("**/analysis/runs/*/children/*", (route) => route.continue());
  const upstream = createServer((req, res) => {
    const path = new URL(req.url!, "http://127.0.0.1");
    const run = Array.from(fixture.runs.values())[0];
    if (
      !run ||
      !path.pathname.startsWith("/v1/analysis/runs/" + run.id + "/") ||
      !req.headers["x-compass-context"]
    ) {
      res.writeHead(404).end();
      return;
    }
    if (path.pathname.endsWith("/events")) {
      connection = res;
      const after = path.searchParams.get("after")!;
      cursors.push(after);
      const start = run.packets.length;
      if (cursors.length === 1) {
        for (const item of [root, peer, inventory, other]) fixture.publishExecution(item);
      } else if (allowed) {
        // 首个包重放上次游标，随后交错兄弟事件、新修订和迟到的旧修订。
        latest = revised;
        fixture.publishExecution({ ...peer, revision: 2, summary: "转化仍在核对" });
        fixture.publishExecution(revised);
        fixture.publishExecution(inventory);
      } else {
        fixture.publishExecution({ ...root, revision: 3, summary: "当前仅可查看概要" });
      }
      const packets = run.packets.slice(cursors.length === 2 ? start - 1 : start);
      const seq = packets.at(-1)!.seq!;
      delivered.push(seq);
      const data = {
        protocol: "compass.run",
        version: 2,
        sessionId: run.sessionId,
        mode: "delta",
        packets,
        cursors: [{ runId: run.id, seq }],
        page: null,
      };
      res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store" });
      res.write(
        "id: " + run.id + ":" + seq + "\nevent: agent\ndata: " + JSON.stringify(data) + "\n\n",
      );
      return;
    }

    const pathId = path.pathname.split("/").at(-1);
    res.setHeader("Content-Type", "application/json");
    if (!allowed || (pathId !== childRunId && pathId !== wrong)) {
      children.push(404);
      res.writeHead(404).end(
        JSON.stringify({
          error: { code: "not_found", message: "无权查看", requestId: randomUUID() },
        }),
      );
      return;
    }
    children.push(200);
    res
      .writeHead(200)
      .end(
        JSON.stringify({ runId: run.id, childRunId, seq: delivered.at(-1), nodes: [root, latest] }),
      );
  });
  upstream.listen(port, "127.0.0.1");
  await EventEmitter.once(upstream, "listening");
  try {
    fixture.holdNext();
    await page.getByLabel("分析问题").fill("月度经营分析");
    await page.getByRole("button", { name: "发送消息", exact: true }).click();
    await expect.poll(() => cursors.length).toBe(1);
    const toggle = page.locator(".analysis-process-toggle");
    await expect(toggle).toBeVisible();
    if ((await toggle.getAttribute("aria-expanded")) === "false") await toggle.click();
    const cards = page.locator('[data-kind="subagent"] > button');
    await expect(cards).toHaveCount(2);
    const stock = cards.filter({ hasText: "库存核对" });
    await stock.press("Enter");
    const rows = page.locator(".analysis-child-trace");
    await expect(rows).toContainText(inventory.title);
    await expect(rows).not.toContainText(other.title);

    connection!.destroy();
    await expect.poll(() => cursors.length).toBe(2);
    expect(cursors[1]).toBe(delivered[0]);
    await expect(rows).toContainText(revised.title);
    await expect(rows).not.toContainText(inventory.title);
    await expect(rows).not.toContainText(other.title);
    await expect(rows.locator("li")).toHaveCount(1);
    const run = Array.from(fixture.runs.values())[0];
    const mismatch = await page.request.get(
      "/api/web/v1/analysis/runs/" +
        run.id +
        "/children/" +
        wrong +
        "?" +
        new URLSearchParams({ tenantId, workspaceId }),
    );
    expect(mismatch.status()).toBe(503);
    expect(await mismatch.text()).not.toContain(revised.title);

    // 在实际连接断开后撤销详情权限，后续父事件仅包含仍可见的概要。
    connection!.destroy();
    allowed = false;
    await expect.poll(() => cursors.length).toBe(3);
    expect(cursors[2]).toBe(delivered[1]);
    await expect(stock).toContainText("当前仅可查看概要");
    await expect(page.getByText("此执行过程不可访问")).toBeVisible();
    await expect(rows).toHaveCount(0);
    await expect(page.getByText(revised.title, { exact: false })).toHaveCount(0);
    expect(children).toContain(404);

    allowed = true;
    await stock.click();
    await stock.click();
    await expect(rows).toContainText(revised.title);
    await expect(rows.locator("li")).toHaveCount(1);
    await expect(rows).not.toContainText(other.title);
    await expect(cards).toHaveCount(2);
  } finally {
    console.log("TC-02", JSON.stringify({ cursors, delivered, children }));
    upstream.closeAllConnections();
    upstream.close();
  }
});

test("自动续轮中修改目标，预算用尽后显示实际用量，取消需二次确认", async ({ page, context }) => {
  const fixture = await enter(page, context);
  const { id } = inventoryBranch();
  const actions: string[] = [];
  const headers = { "X-Compass-View-Revision": fixture.revision, "Cache-Control": "no-store" };
  await page.route("**/analysis/sessions/*/goal**", (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON();
      actions.push(body.action);
      if (body.action === "interrupt") {
        expect(body).toMatchObject({ goalId: id, expectedRevision: 1 });
        // 插话命令返回时仍在运行，必须等到原 Run 可见终态后才允许提交问题。
      } else {
        expect(body).toMatchObject({ action: "cancel", goalId: id, expectedRevision: 3 });
      }
    }
    const edited = fixture.runs.size === 2;
    const canceled = actions.includes("cancel");
    const status = canceled
      ? "canceled"
      : edited
        ? "budget_limited"
        : actions.length
          ? "paused"
          : "active";
    return route.fulfill({
      headers,
      json: {
        runId: [...fixture.runs.keys()].at(-1),
        automatic: status === "active",
        goal: {
          goalId: id,
          revision: canceled ? 4 : edited ? 3 : actions.length ? 2 : 1,
          status,
          contract: {
            objective: edited ? "限定华东销售分析" : "月度经营分析",
            acceptance: [{ id: "a1", text: "核对销售" }],
            constraints: [],
          },
          usage: {
            rounds: edited ? 3 : 2,
            tokens: edited ? 10300 : 7000,
            costMicrousd: edited ? 20600 : 14000,
            overrun: edited,
            tokensPct: edited ? 103 : 70,
            costPct: 4,
          },
          budget: { maxRounds: 3, tokens: 10000, costMicrousd: 500000 },
          satisfied: edited ? ["a1"] : [],
          todos: ["复核营销投放"],
          counts: { openTodos: 1, conflicts: 0, stale: 0, reusedCalls: 0 },
        },
      },
    });
  });
  fixture.holdNext();
  const input = page.getByLabel("分析问题");
  const send = page.getByRole("button", { name: "发送消息", exact: true });
  await input.fill("月度经营分析");
  await send.click();
  const panel = page.getByRole("region", { name: "长任务目标" });
  await expect(panel.locator("summary")).toContainText("2/3 轮");
  await panel.locator("summary").click();
  await panel.getByRole("button", { name: "修改目标" }).click();
  await expect(input).toBeFocused();
  await expect(input).toHaveValue("修改目标：");
  await input.press("End");
  await input.pressSequentially("只看华东");
  await send.click();
  await expect.poll(() => actions).toEqual(["interrupt"]);
  expect(fixture.runs.size).toBe(1);
  fixture.releaseTerminal();
  await expect.poll(() => fixture.runs.size).toBe(2);
  const [original, edit] = [...fixture.runs.values()];
  expect(original.public.status).toBe("canceled");
  expect(edit.request.question).toBe("修改目标：只看华东");
  await expect(panel.locator("summary")).toContainText("预算已用尽");
  await expect(panel.locator("summary")).toContainText("3/3 轮");
  await expect(panel).toContainText("限定华东销售分析");
  await expect(panel).toContainText("10,300 Token");
  await expect(panel).toContainText("已超出预算");
  await expect(panel).toContainText("已达成 · 核对销售");
  await expect(panel).toContainText("复核营销投放");
  await expect(panel.getByRole("button", { name: "恢复目标" })).toHaveCount(0);
  const cancel = panel.getByRole("button", { name: "取消目标" });
  page.once("dialog", (dialog) => dialog.dismiss());
  await cancel.click();
  expect(actions).toEqual(["interrupt"]);
  page.once("dialog", (dialog) => dialog.accept());
  await cancel.click();
  await expect(panel.locator("summary")).toContainText("已取消");
  expect(actions).toEqual(["interrupt", "cancel"]);
});
