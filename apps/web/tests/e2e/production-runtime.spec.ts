import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import {
  allowedDetail,
  answerText,
  narrationText,
  ProductionRuntimeFixture,
  runtimeIds,
} from "./production-runtime.fixture";

// Real Web authentication and product UI; Agent v2 responses are isolated per browser context.
// Physical queue admission, Worker leases and server filtering are verified by integration tests.
const tenantId = "99500000-0000-4000-8000-000000000010";
const workspaceId = "99500000-0000-4000-8000-000000000020";
const analysisPath = `/t/${tenantId}/w/${workspaceId}/analysis`;
const origin = `http://127.0.0.1:${process.env.WEB_TEST_PORT ?? 8110}`;
const password = process.env.WEB_TEST_PASSWORD ?? "teaching-995-only-password";
test.use({ storageState: process.env.WEB_TEST_STORAGE_STATE });

async function enter(page: Page, context: BrowserContext) {
  const query = new URLSearchParams({ tenantId, workspaceId, pageId: "analysis-new" });
  let session = await context.request.get(`/api/web/v1/session?${query}`);
  if (session.status() === 401) {
    const login = await context.request.post("/api/web/v1/auth/login", {
      headers: { origin },
      data: { loginName: "teaching.admin", password },
    });
    expect(login.status()).toBe(200);
    session = await context.request.get(`/api/web/v1/session?${query}`);
  }
  expect(session.status()).toBe(200);
  const revision = session.headers()["x-compass-view-revision"];
  expect(revision).toBeTruthy();
  const supported = { state: "supported", reason: "isolated UI contract" };
  await page.route("**/api/web/v1/models/available?**", (route) =>
    route.fulfill({
      headers: { "X-Compass-View-Revision": revision, "Cache-Control": "no-store" },
      json: {
        items: [
          {
            id: "98400000-0000-4000-8000-000000000101",
            alias: "Runtime test model",
            api_model: "runtime-test",
            kind: "llm",
            capabilities: {
              sync: supported,
              stream: supported,
              tools: supported,
              thinking: supported,
              json_output: supported,
              schema_output: supported,
              reasoning_efforts: [],
            },
          },
        ],
      },
    }),
  );
  const fixture = new ProductionRuntimeFixture(page, revision);
  await fixture.install();
  await page.goto(analysisPath);
  await expect(page.locator("[data-protected-root]")).toBeVisible();
  await expect(page.getByLabel("选择 Chat 主模型")).toBeEnabled();
  return fixture;
}

async function submit(page: Page, fixture: ProductionRuntimeFixture, question: string) {
  await page.getByLabel("分析问题").fill(question);
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect.poll(() => fixture.submissions.length).toBe(1);
  await expect(page).toHaveURL(new RegExp(`session=${runtimeIds.session}`));
  await expect(page.locator(`[data-run-id="${runtimeIds.run}"]`)).toBeVisible();
}

for (const width of [1440, 390]) {
  test(`queued Run survives refresh and starts in the same turn at ${width}px`, async ({
    page,
    context,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    const fixture = await enter(page, context);
    await submit(page, fixture, `排队任务 ${width}`);
    const status = page.getByRole("region", { name: "任务状态与操作" });
    await expect(status).toContainText("等待执行");
    await expect(page.getByRole("region", { name: "最终回答" })).toHaveCount(0);
    fixture.update((protocol) => protocol.transition("paused", "queued"));
    await page.reload();
    await expect(status).toContainText("等待执行");
    await expect(status.getByRole("button", { name: "继续任务", exact: true })).toHaveCount(0);
    await expect(status.getByRole("button", { name: "批准执行", exact: true })).toHaveCount(0);
    await expect(status.getByRole("button", { name: "终止任务", exact: true })).toBeEnabled();
    expect(fixture.controls).toEqual([]);
    fixture.update((protocol) => protocol.begin());
    await expect(status).toContainText("正在执行");
    fixture.update((protocol) => protocol.complete());
    await expect(page.getByRole("region", { name: "最终回答" })).toHaveText(answerText);
    await expect(page.locator("[data-run-id]")).toHaveCount(1);
    expect(fixture.submissions).toHaveLength(1);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
    ).toBe(true);
  });
}

test("429 keeps the question and admission key until the user retries", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.rejectSubmissions = 1;
  const input = page.getByLabel("分析问题"),
    text = "队列满时保留这条经营分析问题";
  await input.fill(text);
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect.poll(() => fixture.submissions.length).toBe(1);
  await expect(page.locator("section[data-chat-state]").getByRole("alert")).toContainText(
    "稍后重试",
  );
  await expect(input).toHaveValue(text);
  await expect(page).not.toHaveURL(/session=/);
  await expect(page.locator("[data-run-id]")).toHaveCount(0);
  expect(fixture.protocol).toBeNull();
  await page.clock.install();
  await page.clock.fastForward(2500);
  expect(fixture.submissions).toHaveLength(1);
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  await expect.poll(() => fixture.submissions.length).toBe(2);
  expect(fixture.submissions[1].requestId).toBe(fixture.submissions[0].requestId);
  expect(fixture.submissions[1].question).toBe(text);
  await expect(page.getByRole("region", { name: "任务状态与操作" })).toContainText("等待执行");
});

test("only structured success folds the process once and keyboard reopening survives duplicate frames", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.duplicateFrames = true;
  await submit(page, fixture, "不要按旁白文字切换最终回答");
  fixture.update((protocol) => protocol.begin());
  const process = page.locator(".analysis-process-toggle");
  const node = page.locator(`[data-node-id="${runtimeIds.node}"]`);
  await expect(process).toHaveAttribute("aria-expanded", "true");
  await node.locator(".ui-execution-heading").click();
  await expect(node).toContainText(narrationText);
  await expect(page.getByRole("region", { name: "最终回答" })).toHaveCount(0);
  await node.locator(".ui-execution-heading").focus();
  fixture.update((protocol) => protocol.complete());
  await expect(page.getByRole("region", { name: "最终回答" })).toHaveText(answerText);
  await expect(process).toHaveAttribute("aria-expanded", "false");
  await expect(process).toBeFocused();
  await process.press("Enter");
  await expect(process).toHaveAttribute("aria-expanded", "true");
  await page.evaluate(() => window.dispatchEvent(new Event("compass-sessions-changed")));
  await expect(node).toContainText(narrationText);
  await expect(process).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByRole("region", { name: "最终回答" })).toHaveCount(1);
  expect(fixture.submissions).toHaveLength(1);
  expect(fixture.controls).toEqual([]);
});

test("an explicit process expansion before completion keeps the user's preference", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  await submit(page, fixture, "保留我主动展开的过程");
  fixture.update((protocol) => protocol.begin());
  const process = page.locator(".analysis-process-toggle");
  await expect(page.locator(`[data-node-id="${runtimeIds.node}"]`)).toContainText("渠道查询");
  await process.click();
  await expect(process).toHaveAttribute("aria-expanded", "false");
  await process.click();
  await expect(process).toHaveAttribute("aria-expanded", "true");
  fixture.update((protocol) => protocol.complete());
  await expect(page.getByRole("region", { name: "最终回答" })).toHaveText(answerText);
  await expect(process).toHaveAttribute("aria-expanded", "true");
});

test("a disconnected queued Run reconnects to one completed answer without resubmission", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  fixture.disconnectNext = true;
  fixture.duplicateFrames = true;
  await submit(page, fixture, "断线后继续同一个排队任务");
  await expect(page.getByText(/连接已中断，正在重新连接/)).toBeVisible();
  fixture.update((protocol) => {
    protocol.begin();
    protocol.complete();
  });
  await expect(page.getByRole("region", { name: "最终回答" })).toHaveText(answerText);
  await expect(page.locator(".analysis-process-toggle")).toHaveAttribute("aria-expanded", "false");
  await page.reload();
  await expect(page.getByRole("region", { name: "最终回答" })).toHaveCount(1);
  await expect(page.getByRole("region", { name: "最终回答" })).toHaveText(answerText);
  expect(fixture.submissions).toHaveLength(1);
  expect(fixture.controls).toEqual([]);
});

test("a current-scope snapshot removes previously authorized tool details on reload", async ({
  page,
  context,
}) => {
  const fixture = await enter(page, context);
  await submit(page, fixture, "检查当前授权范围的工具详情");
  fixture.update((protocol) => protocol.begin());
  const node = page.locator(`[data-node-id="${runtimeIds.node}"]`);
  await expect(node).toContainText("渠道查询");
  await node.locator(".ui-execution-heading").click();
  await expect(node).toContainText(allowedDetail);
  const boundary = fixture.delivered.length;
  fixture.update((protocol) => protocol.restrictDetails());
  await page.reload();
  await expect(node).toContainText("渠道查询");
  await node.locator(".ui-execution-heading").click();
  await expect(node).toContainText("已保留允许的执行状态。");
  await expect(page.locator("body")).not.toContainText(allowedDetail);
  expect(fixture.delivered.slice(boundary).length).toBeGreaterThan(0);
  expect(JSON.stringify(fixture.delivered.slice(boundary))).not.toContain(allowedDetail);
  const snapshot = fixture.protocol!.snapshot();
  const object = snapshot.packets.find((packet) => packet.event.type === "view.upsert")!;
  expect(object.event.payload).toMatchObject({ objectId: runtimeIds.node });
  expect(fixture.submissions).toHaveLength(1);
});

for (const terminal of ["failed", "canceled"] as const) {
  test(`${terminal} leaves incomplete analysis visible without a successful answer`, async ({
    page,
    context,
  }) => {
    const fixture = await enter(page, context);
    await submit(page, fixture, `检查 ${terminal} 的未完成回答`);
    fixture.update((protocol) => {
      protocol.begin();
      protocol.complete(terminal);
    });
    const status = page.getByRole("region", { name: "任务状态与操作" });
    await expect(status).toContainText(terminal === "failed" ? "执行失败" : "已终止");
    await expect(page.getByRole("region", { name: "最终回答" })).toHaveCount(0);
    await expect(page.locator(".analysis-process-toggle")).toHaveAttribute("aria-expanded", "true");
    await page.reload();
    await expect(status).toContainText(terminal === "failed" ? "执行失败" : "已终止");
    await expect(page.getByRole("region", { name: "最终回答" })).toHaveCount(0);
    expect(fixture.submissions).toHaveLength(1);
  });
}
