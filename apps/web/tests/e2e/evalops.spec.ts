import { expect, test, type Page } from "@playwright/test";
import type { EvalCoverage, EvalPool } from "../../src/contracts/evalops";

const origin = `http://127.0.0.1:${process.env.WEB_TEST_PORT ?? 8110}`;
const query = new URLSearchParams({
  tenantId: "99500000-0000-4000-8000-000000000010",
  workspaceId: "99500000-0000-4000-8000-000000000020",
});
const endpoint = "/api/web/v1/evalops/cases";

async function pool(page: Page, q = "") {
  const params = new URLSearchParams(query);
  params.set("kind", "run");
  if (q) params.set("q", q);
  const response = await page.request.get(`${endpoint}?${params}`);
  expect(response.status()).toBe(200);
  const result: EvalPool = await response.json();
  expect(result.items.length).toBeLessThanOrEqual(result.pageSize);
  expect(result.items.every(({ record }) => record?.source_ref.kind === "run")).toBe(true);
  return result;
}

async function changeResults(page: Page, action: () => Promise<unknown>) {
  const result = page.waitForResponse(
    (r) => r.request().method() === "GET" && new URL(r.url()).pathname === endpoint,
  );
  await action();
  const response = await result;
  expect(response.status()).toBe(200);
  const data: EvalPool = await response.json();
  const params = new URL(response.url()).searchParams;
  expect(params.get("page")).toBe(String(data.page));
  await expect(page.locator(".eval-pool tbody tr")).toHaveCount(data.items.length);
  return { data, params };
}

test.beforeEach(async ({ page }) => {
  const login = await page.request.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: { loginName: "teaching.platform", password: process.env.WEB_TEST_PASSWORD },
  });
  expect(login.status()).toBe(200);
  await page.goto("/t/yuanshan/w/zongbu/admin/evalops");
  await expect(page.getByRole("navigation", { name: "EvalOps 功能" })).toBeVisible();
});

test("从管理与治理直达 EvalOps，旧书签转到新路径并保留功能页", async ({ page }) => {
  const root = "/t/yuanshan/w/zongbu/admin";
  const sidebar = page.getByRole("navigation", { name: "二级导航" });
  const link = sidebar.getByRole("link", { name: "EvalOps", exact: true });
  await expect(link).toHaveAttribute("href", root + "/evalops");
  await expect(link).toHaveAttribute("aria-current", "page");
  await expect(sidebar.getByRole("link", { name: "质量与发布" })).toHaveCount(0);
  await expect(page.locator(".breadcrumb")).toHaveText("管理与治理 / EvalOps");
  await expect(page.getByRole("navigation", { name: "管理页签" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /^(质量门禁|组合发布|受控实验)$/ })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "评测集", exact: true })).toHaveCount(1);
  await sidebar.getByRole("link", { name: "运行与调度" }).click();
  await expect(page.getByRole("navigation", { name: "管理页签" })).toBeVisible();
  await link.press("Enter");
  await expect(page).toHaveURL(origin + root + "/evalops");
  await expect(page.getByRole("heading", { name: "候选样本库" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "管理页签" })).toHaveCount(0);
  await page.goto(root + "/quality/evalops#dictionary");
  await expect(page).toHaveURL(origin + root + "/evalops#dictionary");
  await expect(page.getByRole("heading", { name: "特征字典" })).toBeVisible();
});

test("候选库只接受业务来源，字典按价值分级", async ({ page }) => {
  await expect(page.getByLabel("样本来源", { exact: true })).toHaveCount(0);
  await expect(page.locator(".evalops")).not.toContainText("课堂模拟");
  const old = await page.request.get(`${endpoint}?kind=classroom&${query}`);
  expect(old.status()).toBe(422);
  const search = page.getByLabel("搜索问题或样本编号");
  await search.fill("上周销售额是多少？");
  await page.locator('a[href="#dictionary"]').click();
  const fields = page.locator(".eval-fields tbody tr");
  await expect(fields).toHaveCount(20);
  for (const [grade, count] of Object.entries({ P1: 16, P2: 44, P3: 8, all: 88 })) {
    await page.locator(`[data-level="${grade}"]`).click();
    await expect(fields).toHaveCount(count);
  }
  await page.locator('a[href="#pool"]').first().click();
  await expect(search).toHaveValue("上周销售额是多少？");
});

test("字典按枚举和使用能力检索，动态选项按需读取，失败可重试", async ({ page }) => {
  const optionsPath = "/api/web/v1/evalops/options";
  let dynamicRequests = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === optionsPath) dynamicRequests++;
  });
  await page.getByRole("link", { name: "特征字典" }).press("Enter");
  const rows = page.locator(".eval-fields tbody tr");
  const input = page.getByLabel("搜索特征、字段或枚举值");
  const type = page.getByLabel("数据类型", { exact: true });
  const capability = page.getByLabel("使用能力", { exact: true });
  const dialog = page.getByRole("dialog");
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await input.fill("BOARD_CREATE");
  await type.selectOption({ label: "多选枚举" });
  await capability.selectOption({ label: "支持标注" });
  await expect(rows).toHaveCount(1);
  await button("业务场景").press("Enter");
  await expect(dialog).toHaveAccessibleName("业务场景");
  const values = dialog.getByRole("table", { name: "取值列表" }).locator("tbody tr");
  await expect(values).toHaveCount(9);
  const board = values.filter({ hasText: "board_create" });
  await expect(board.locator("td")).toHaveText(["board_create", "看板创建", /新建看板/]);
  await expect(dialog).toContainText("仅在入库预览时补充缺失的业务场景");
  await page.keyboard.press("Escape");
  await expect(button("业务场景")).toBeFocused();
  await expect(input).toHaveValue("BOARD_CREATE");
  await input.fill("新建看板");
  await expect(rows).toHaveCount(1);
  await type.selectOption({ label: "单选枚举" });
  await expect(page.getByText(/没有符合条件的特征/)).toBeVisible();
  await button("清空筛选").press("Enter");
  await expect(rows).toHaveCount(88);
  await expect(type).toHaveValue("");
  await expect(capability).toHaveValue("");
  await capability.selectOption({ label: "支持分布" });
  await expect(rows).toHaveCount(18);
  await button("历史对话轮数").press("Enter");
  await expect(dialog).toContainText("按精确整数统计");
  await expect(dialog).toContainText("评测集详情");
  await page.keyboard.press("Escape");
  await page.locator('[data-level="P3"]').click();
  await expect(rows).toHaveCount(0);
  await button("清空筛选").press("Enter");
  await expect(rows).toHaveCount(88);
  expect(dynamicRequests).toBe(0);

  const authorized = (await pool(page)).options;
  const optionsRoute = "**/evalops/options?**";
  await page.route(optionsRoute, (route) =>
    route.fulfill({ status: 503, json: { error: { message: "选项暂不可用" } } }),
  );
  await button("所属部门").press("Enter");
  await expect(dialog.getByRole("alert")).toContainText("选项暂不可用");
  await page.unroute(optionsRoute);
  for (const [trigger, key] of [
    ["重试", "dept"],
    ["实际路由场景", "scene"],
  ] as const) {
    const received = page.waitForResponse((r) => new URL(r.url()).pathname === optionsPath);
    await button(trigger).press("Enter");
    const response = await received;
    expect(response.status()).toBe(200);
    expect(await response.json()).toEqual(authorized);
    if (authorized[key].length) {
      await expect(dialog.getByRole("listitem")).toHaveText(authorized[key]);
    } else {
      await expect(dialog.getByText("当前工作区暂无可见取值。")).toBeVisible();
    }
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
  }
  await expect(button("实际路由场景")).toBeFocused();
});

test("覆盖率读取失败保留字典，重试后按可见样本核对采集状态与缺失原因", async ({ page }) => {
  const expected = (await pool(page)).available;
  const route = "**/evalops/coverage?**";
  await page.route(route, (r) =>
    r.fulfill({ status: 503, json: { error: { message: "统计读取失败" } } }),
  );
  await page.getByRole("link", { name: "特征字典" }).press("Enter");
  await expect(page.locator(".evalops").getByRole("alert")).toContainText("覆盖率统计暂不可用");
  const input = page.getByLabel("搜索特征、字段或枚举值");
  const status = page.getByRole("combobox", { name: "采集状态", exact: true });
  await expect(status).toBeDisabled();
  await input.fill("board_create");
  const scenarios = page.getByRole("button", { name: "业务场景", exact: true });
  await scenarios.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("table", { name: "取值列表" }).locator("tbody tr")).toHaveCount(9);
  await page.unroute(route);
  const restored = page.waitForResponse(
    (r) => new URL(r.url()).pathname === "/api/web/v1/evalops/coverage",
  );
  await dialog.getByRole("button", { name: "重试统计" }).press("Enter");
  const response = await restored;
  expect(response.status()).toBe(200);
  const summary: EvalCoverage = await response.json();
  expect(summary.total).toBe(expected);
  expect(Object.keys(summary.fields)).toHaveLength(88);
  const section = dialog.getByRole("region", { name: "采集状态与覆盖率" });
  const field = summary.fields.scenarios;
  const applicable = expected - field.notApplicable;
  const missing = Object.values(field.reasons).reduce((n, count) => n + count, 0);
  expect(field.known + missing).toBe(applicable);
  await expect(section).toBeVisible();
  if (applicable) {
    await expect(section).toContainText(`有值 ${field.known} 条（含人工补充 ${field.manual} 条）`);
    await expect(section).toContainText(`缺失 ${missing} 条 · 不适用 ${field.notApplicable} 条`);
    await expect(section.locator(".eval-reasons dt")).toHaveCount(
      Object.values(field.reasons).filter(Boolean).length,
    );
  }
  await page.keyboard.press("Escape");
  await expect(scenarios).toBeFocused();
  await expect(input).toHaveValue("board_create");
  await expect(status).toBeEnabled();
  const rows = page.locator(".eval-fields tbody tr");
  const classification = await rows.locator(".eval-collection").innerText();
  if (applicable)
    await expect(rows.locator(".eval-rate")).toContainText(`${field.known} / ${applicable}`);
  else await expect(rows.locator(".eval-rate")).toHaveCount(0);
  await input.fill("");
  await status.selectOption({ label: classification });
  const displayed = await rows.locator(".eval-collection").allTextContents();
  expect(displayed.length).toBeGreaterThan(0);
  expect(displayed.every((s) => s === classification)).toBe(true);
  await page.getByRole("button", { name: "清空筛选" }).press("Enter");
  await expect(rows).toHaveCount(88);
});

test("按业务运行原文预览、取消、无金标入库、按修订重开", async ({ page }) => {
  const id = process.env.WEB_TEST_EVALOPS_RUN_ID ?? "";
  test.skip(!id, "指定隔离 Agent 工作区已结算的 WEB_TEST_EVALOPS_RUN_ID 后执行联调");
  test.setTimeout(90000);
  const original = await page.request.get(
    `/api/web/v1/evalops/preview?kind=run&run_id=${id}&${query}`,
  );
  expect(original.status()).toBe(200);
  const { source, existing_id: saved } = await original.json();
  expect(source.source_ref.task_id).toBe(id);
  const before = await pool(page);
  const press = async (name: string | RegExp) => {
    const button = page.getByRole("button", { name, exact: true });
    await button.focus();
    await button.press("Enter");
  };
  const dialog = page.getByRole("dialog");
  async function preview() {
    await press("从运行入库");
    await page.getByLabel("搜索问题或运行编号").fill(id);
    await expect(page.getByRole("radio")).toHaveCount(1);
    await page.getByRole("radio", { name: new RegExp(id) }).check();
    await press("预览样本");
    await expect(dialog.locator(".eval-question")).toHaveText(source.question);
    await expect(page.getByLabel("运行来源")).toHaveCount(0);
  }
  await preview();
  await press("样本特征");
  await press("回答与过程");
  await press("重新选择");
  await expect(page.getByLabel("搜索问题或运行编号")).toHaveValue(id);
  await expect(page.getByRole("radio", { name: new RegExp(id) })).toBeChecked();
  await page.keyboard.press("Escape");
  expect((await pool(page)).total).toBe(before.total);
  await preview();
  await press(saved ? "查看已有样本" : "确认入库");
  await expect(dialog).toContainText("金标待标注");
  await expect(dialog.locator(".eval-question")).toHaveText(source.question);
  const after = await pool(page);
  expect(after.total).toBe(before.total + (saved ? 0 : 1));
  const caseId = saved ?? after.items[0].case_id;
  const match = await pool(page, `${caseId}@v1`);
  expect(match.total).toBe(1);
  const item = match.items[0];
  expect(item.record?.source_ref.task_id).toBe(id);
  expect(item.record?.question).toBe(source.question);
  expect(item.record?.gold).toBeNull();
  expect(item.case_version).toBe(1);
  const absent = await page.request.get(`${endpoint}/${item.case_id}/2?${query}`);
  expect(absent.status()).toBe(404);
  await page.keyboard.press("Escape");
  await preview();
  await press("查看已有样本");
  await expect(dialog).toContainText(`${item.case_id} · v1`);
  await expect(dialog.locator(".eval-question")).toHaveText(source.question);
  expect((await pool(page)).total).toBe(after.total);
});

test("分布覆盖全部命中，切换维度和组合筛选由服务端返回结果", async ({ page }) => {
  const all = await pool(page);
  test.skip(!all.total, "需要至少一条可用的业务样本");
  const dimension = page.getByLabel("分布维度", { exact: true });
  await expect(dimension).toHaveValue("status");
  const counts = page.locator(".eval-buckets strong");
  const status = all.distributions.find((d) => d.key === "status")!.buckets;
  expect(status.reduce((sum, b) => sum + b.count, 0)).toBe(all.total);
  expect(status.reduce((sum, b) => sum + b.percent, 0)).toBeCloseTo(100);
  const completed = status.find((b) => b.label === "已完成") ?? status[0];
  const selectedStatus = await changeResults(page, () =>
    page.locator(`.eval-buckets [data-label="${completed.label}"] button`).press("Enter"),
  );
  expect(selectedStatus.data.total).toBe(completed.count);
  await changeResults(page, () => page.getByRole("button", { name: "清空筛选" }).press("Enter"));
  await expect(counts).toHaveText(status.map((b) => String(b.count)));

  await dimension.selectOption("action");
  const actions = all.distributions.find((d) => d.key === "action")!.buckets;
  const first = actions.find((b) => b.label === "先查" && b.count) ?? actions.find((b) => b.count)!;
  const action = await changeResults(page, () =>
    page.locator(`.eval-buckets [data-label="${first.label}"] button`).press("Enter"),
  );
  expect(JSON.parse(action.params.get("filters")!)).toEqual({ action: first.label });
  expect(action.data.total).toBe(first.count);
  expect(action.data.available).toBe(all.available);
  const published = action.data.distributions.find((d) => d.key === "published")!.buckets;
  const second =
    published.find((b) => b.label === "是" && b.count) ?? published.find((b) => b.count)!;
  await page.getByRole("button", { name: "更多筛选" }).click();
  const combined = await changeResults(page, () =>
    page.getByLabel("已发布看板", { exact: true }).selectOption(second.label),
  );
  expect(JSON.parse(combined.params.get("filters")!)).toEqual({
    action: first.label,
    published: second.label,
  });
  expect(combined.data.total).toBe(second.count);
  const distribution = combined.data.distributions.find((d) => d.key === "status")!.buckets;
  expect(distribution.reduce((sum, b) => sum + b.count, 0)).toBe(second.count);
  await dimension.selectOption("status");
  await expect(counts).toHaveText(distribution.map((b) => String(b.count)));
  const clear = await changeResults(page, () =>
    page.getByRole("button", { name: "清空筛选" }).click(),
  );
  expect(clear.params.has("filters")).toBe(false);
  expect(clear.data.total).toBe(all.total);
});

test("查询失败隐藏旧列表和分布，重试保留搜索条件", async ({ page }) => {
  await expect(page.locator(".eval-count")).toContainText("条");
  await page.route(
    "**/evalops/cases?**",
    (route) => route.fulfill({ status: 503, json: { error: { message: "取样服务暂不可用" } } }),
    { times: 1 },
  );
  const input = page.getByLabel("搜索问题或样本编号");
  const q = "00000000-0000-0000-0000-000000000000@v2";
  await input.fill(q);
  await expect(page.locator(".eval-error")).toContainText("取样服务暂不可用");
  await expect(page.locator(".eval-distribution, .eval-pool")).toHaveCount(0);
  const retry = await changeResults(page, () =>
    page.getByRole("button", { name: "重试", exact: true }).press("Enter"),
  );
  expect(retry.params.get("q")).toBe(q);
  await expect(input).toHaveValue(q);
  await expect(page.getByText("未找到该版本", { exact: true })).toBeVisible();
});

test("翻页只返回当前页，跨页对比复核两份来源，按修订检索回到首页", async ({ page }) => {
  const all = await pool(page);
  test.skip(all.total <= all.pageSize, "需要至少两页可见的业务样本");
  expect(all.pageSize).toBe(12);
  await expect(page.locator(".eval-pool tbody tr")).toHaveCount(all.pageSize);
  const first = all.items[0];
  await page.getByRole("checkbox", { name: `选择 ${first.case_id} 对比` }).check();
  const { data: second } = await changeResults(page, () =>
    page.getByRole("button", { name: "下一页", exact: true }).press("Enter"),
  );
  expect(second.page).toBe(2);
  expect(second.total).toBe(all.total);
  expect(second.items).toHaveLength(Math.min(all.pageSize, all.total - all.pageSize));
  expect(second.items.some((r) => all.items.some((l) => r.case_id === l.case_id))).toBe(false);
  expect(second.distributions).toEqual(all.distributions);
  const other = second.items[0];
  await page.getByRole("checkbox", { name: `选择 ${other.case_id} 对比` }).check();
  const review = [first, other].map(({ case_id, case_version }) =>
    page.waitForResponse(
      (r) => new URL(r.url()).pathname === `${endpoint}/${case_id}/${case_version}`,
    ),
  );
  const compare = page.getByRole("button", { name: /对比样本/ });
  await compare.press("Enter");
  for (const response of await Promise.all(review)) expect(response.status()).toBe(200);
  await expect(page.locator(".eval-pair")).toContainText(first.case_id);
  await expect(page.locator(".eval-pair")).toContainText(other.case_id);
  await page.keyboard.press("Escape");
  await expect(compare).toBeFocused();
  const input = page.getByLabel("搜索问题或样本编号");
  const q = `${other.case_id}@v${other.case_version}`;
  const exact = await changeResults(page, () => input.fill(q));
  expect(exact.data.page).toBe(1);
  expect(exact.params.get("q")).toBe(q);
  expect(exact.data.total).toBe(1);
  await expect(page.locator(".eval-pool")).toContainText(other.case_id);
  await expect(compare).toBeDisabled();
  await input.fill(`${other.case_id}@v2`);
  await expect(page.getByText("未找到该版本", { exact: true })).toBeVisible();
});
