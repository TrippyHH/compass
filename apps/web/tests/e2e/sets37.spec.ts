import { randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { test, expect, type Page } from "@playwright/test";
import type { SetResponse } from "../../src/contracts/evalops-sets";

const origin = "http://127.0.0.1:" + (process.env.WEB_TEST_PORT ?? 8110);
const root = process.env.WEB_TEST_EVALOPS_PATH ?? "/t/yuanshan/w/zongbu/admin/evalops";
const prepareFixture = process.env.WEB_TEST_SETS37_FIXTURE === "true";
async function checkLayout(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  const body = page.locator(".dialog-body");
  if (await body.isVisible())
    expect(await body.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
}

async function loginForSets(page: Pick<Page, "request">) {
  const login = await page.request.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: {
      loginName: process.env.WEB_TEST_EVALOPS_USER ?? "teaching.platform",
      password: process.env.WEB_TEST_PASSWORD,
    },
  });
  expect(login.status()).toBe(200);
}

test.beforeAll(async ({ request }) => {
  if (!prepareFixture) return;
  if (process.env.WEB_TEST_EXTERNAL_SERVER === "true")
    throw new Error("自动准备样本仅适用于 Playwright 启动的本地测试服务器。");
  await loginForSets({ request });
  const { cookies } = await request.storageState();
  const session = cookies.find((item) => item.name === "compass-dev-session");
  if (!session) throw new Error("缺少测试登录会话。");
  execFileSync(
    process.execPath,
    [fileURLToPath(new URL("../fixtures/sets37.mjs", import.meta.url))],
    {
      env: { ...process.env, COMPASS_EVALOPS_SESSION: session.value, WEB_PUBLIC_ORIGIN: origin },
      stdio: "inherit",
    },
  );
});

// 隔离测试库预先导入一条可见的候选样本。只操作本次新建的通用集合。
test("通用评测集从候选选题、独立复核、冻结到按版重开", async ({ page }) => {
  await loginForSets(page);
  const name = "样本核对 " + randomUUID().slice(0, 10);
  const button = (title: string) => page.getByRole("button", { name: title, exact: true });
  const modal = page.getByRole("dialog");
  await page.goto(root + "#sets");
  await expect(page.getByRole("heading", { name: "评测集", exact: true })).toBeVisible();
  await checkLayout(page);
  await button("新建评测集").press("Enter");
  await modal.getByLabel("评测集名称").fill(name);
  await modal.getByLabel("描述", { exact: true }).fill("核对答复和业务范围");
  await modal.getByLabel("回归评测").check();
  await modal.getByLabel("加入分组").selectOption("validation");
  await modal.getByLabel("候选来源").selectOption("offline");
  await modal.locator(".eval-options").waitFor();
  const candidates = await modal.locator(".eval-options input").count();
  if (!prepareFixture) test.skip(candidates === 0, "专用库需先导入离线候选样本。");
  await modal.locator(".eval-options input").first().check();
  await button("创建草稿").press("Enter");
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await checkLayout(page);
  await page.locator(".sets-actions").first().getByRole("button", { name: /标注/ }).press("Enter");
  const field = (name: string) => modal.getByLabel(name, { exact: true });
  await field("主场景").selectOption("board_create");
  await modal
    .getByRole("group", { name: /次场景/ })
    .getByLabel("报告生成")
    .check();
  await modal.getByText(/指标与口径 ·/).click();
  await field("涉及指标").selectOption("true");
  await field("指标 1 · 名称").fill("支付额");
  await field("指标 1 · 指标歧义").selectOption("true");
  await button("保存标注").press("Enter");
  await expect(modal.getByRole("alert")).toContainText("名称与来源");
  await expect(field("指标 1 · 来源")).toBeFocused();
  await field("指标 1 · 来源").selectOption("question");
  await button("添加指标").click();
  await field("指标 2 · 名称").fill("退款金额");
  await field("指标 2 · 来源").selectOption("context");
  await field("指标 2 · 口径冲突").selectOption("true");
  await field("指标 2 · 冲突来源").fill("到账日、受理日");
  await modal.getByLabel("标注备注", { exact: false }).fill("已复核本题业务范围。");
  await button("保存标注").press("Enter");
  await expect(modal).toHaveCount(0);
  await expect(page.locator(".sets-overview-charts > section")).toHaveCount(3);
  await expect(page.getByRole("columnheader", { name: "操作" })).toBeVisible();
  const extra = page.getByText("更多特征与交叉分析", { exact: true });
  await expect(page.getByLabel("分布维度")).toBeHidden();
  await extra.press("Enter");
  await page.getByLabel("分布维度").selectOption("history_turns");
  await expect(page.locator(".sets-analysis .sets-turn-chart svg")).toBeVisible();
  await page.getByLabel("分布维度").selectOption("matrix");
  await expect(page.getByRole("columnheader", { name: "主场景" })).toBeVisible();
  await extra.press("Enter");
  await page
    .locator(".sets-overview-charts .sets-bars button")
    .filter({ hasText: "报告生成" })
    .press("Enter");
  await expect(page.locator(".sets-table .sets-scenes .eval-tag")).toHaveText([
    "看板创建",
    "报告生成",
  ]);
  await page.getByText("更多筛选", { exact: true }).click();
  await modal.getByText("指标与口径", { exact: true }).press("Enter");
  await page.getByLabel("指标歧义", { exact: true }).selectOption("是");
  await page.getByLabel("口径冲突", { exact: true }).selectOption("是");
  await button("应用筛选").press("Enter");
  await expect(page.getByText("没有符合条件的样本")).toBeVisible();
  await button("查看全部样本").press("Enter");
  await expect(page.locator(".sets-table")).toContainText("已标注");
  await expect(page.getByRole("columnheader", { name: "金标准" })).toBeAttached();
  await button("发布预检").press("Enter");
  await button("开始预检").press("Enter");
  await expect(modal.getByRole("alert")).toContainText("未确认");
  await page.keyboard.press("Escape");
  // 先模拟详情加载失败，重试成功时仍应使用同一个抽屉。
  const detailRoute = "**/evalops/sets?*memberId=*";
  await page.route(detailRoute, (route) => route.abort());
  await button("独立作答").press("Enter");
  await expect(modal.getByRole("button", { name: "重试" })).toBeVisible();
  await page.unroute(detailRoute);
  const drawer = await modal.elementHandle();
  const blind = page.waitForResponse(
    (r) => r.request().method() === "GET" && new URL(r.url()).searchParams.has("memberId"),
  );
  await modal.getByRole("button", { name: "重试" }).press("Enter");
  await expect(modal.getByLabel("我的独立判断")).toBeVisible();
  expect(await drawer.evaluate((node) => node.isConnected)).toBe(true);
  const data: SetResponse = await (await blind).json();
  expect(data.detail?.members.some((m) => m.goldAnswer)).toBe(false);
  expect(data.review?.submitted).toBe(false);
  expect(data.review?.proposal).toBeUndefined();
  expect(data.review?.current).toBeUndefined();
  expect(data.review?.history).toHaveLength(0);
  await button("提交独立稿").press("Enter");
  await expect(modal.getByRole("alert")).toContainText("独立判断");
  const answer = "先明确业务口径，再说明受理范围。";
  await modal.getByLabel("我的独立判断").fill(answer);
  await button("暂存").press("Enter");
  await expect(modal).toHaveCount(0);
  await page.reload();
  await button("独立作答").press("Enter");
  await expect(modal.getByLabel("我的独立判断")).toHaveValue(answer);
  await button("提交独立稿").press("Enter");
  await expect(modal.getByLabel(/必备要点/)).toBeVisible();
  await modal.getByLabel(/必备要点/).fill(answer);
  await modal.getByLabel("成稿说明").fill("根据用户问题和可见前文逐项核对。");
  await button("保存判定稿").press("Enter");
  await modal.getByLabel("复核说明").fill("已按人工约定逐项核对。");
  page.once("dialog", (d) => d.accept());
  await button("确认预期").press("Enter");
  await expect(modal).toHaveCount(0);
  await expect(page.locator(".sets-table")).toContainText("已确认");
  await button("查看金标").press("Enter");
  await button("修订预期").press("Enter");
  await modal.getByLabel("成稿说明").fill("补记核验范围，按当前权限复查。");
  page.once("dialog", (d) => d.accept());
  await button("保存判定稿").press("Enter");
  await expect(modal.getByRole("heading", { name: /第 2 稿/ })).toBeVisible();
  await field("复核说明").fill("复核第 2 稿，原有核验范围仍然适用。");
  page.once("dialog", (d) => d.accept());
  await button("确认预期").press("Enter");
  await expect(modal).toHaveCount(0);
  await expect(page.locator(".sets-table")).toContainText("第 2 稿");
  await button("发布预检").press("Enter");
  await button("开始预检").press("Enter");
  await button("确认发布").press("Enter");
  await button("新建下一版").press("Enter");
  await button("创建草稿").press("Enter");
  await expect(modal).toHaveCount(0);
  if (candidates > 1) {
    await expect(button("添加样本")).toBeVisible();
    await page.getByLabel("样本分组").selectOption("validation");
    await expect(page.getByLabel("样本分组")).toHaveValue("validation");
    await button("添加样本").press("Enter");
    await expect(field("加入分组")).toHaveValue("validation");
    await field("候选来源").selectOption("offline");
    await modal.locator(".eval-options input").first().check();
    await button("添加所选").press("Enter");
    await expect(page.locator(".sets-table tbody tr")).toHaveCount(2);
    const next = await page.locator(".sets-table td:first-child small").last().innerText();
    await page
      .locator(".sets-actions")
      .first()
      .getByRole("button", { name: /标注/ })
      .press("Enter");
    await button("保存并下一条").press("Enter");
    await expect(modal.locator(".sets-question small").first()).toContainText(next.split(" · ")[0]);
    await page.keyboard.press("Escape");
    await expect(modal).toHaveCount(0);
    await expect(page.getByRole("columnheader", { name: "金标准" })).toBeAttached();
  }
  await expect(button("发布预检")).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByLabel("查看版本").selectOption("1");
  await expect(page.locator(".ui-page-heading .eval-tag")).toHaveText("已冻结 · v1");
  await checkLayout(page);
  await button("查看金标").press("Enter");
  await expect(modal).toContainText(answer);
  await expect(button("修订预期")).toHaveCount(0);
  await checkLayout(page);
  await page.keyboard.press("Escape");
  await expect(modal).toHaveCount(0);
});

// 使用第 37 课的验证题包。检查真实数据的展示，取消复核后进度应保持不变。
test("AI 金标准直接显示，打开、取消和筛选保留待复核状态", async ({ page }) => {
  await loginForSets(page);
  await page.goto(root + "#sets");
  await expect(page.getByRole("heading", { name: "评测集", exact: true })).toBeVisible();
  const jev = page.getByRole("link", { name: /JEV 意图分流.*(?:90|93|150|153) 条样本/ });
  if (!prepareFixture) test.skip(!(await jev.count()), "专用库需先导入第 37 课验证题包。");
  const count = /(?:93|153) 条样本/.test(await jev.innerText()) ? 93 : 90;
  await jev.press("Enter");
  const table = page.locator(".sets-table");
  const row = table.getByRole("row").filter({ hasText: "C001" });
  const answer = row.locator(".sets-answer");
  const review = row.getByRole("button", { name: "复核", exact: true });
  await expect(row.locator("td:not(:last-child) button")).toHaveCount(0);
  await expect(row.locator("td:last-child button")).toHaveText(["标注", "复核"]);
  await expect(answer).toContainText("经营指标快查");
  await expect(row.locator(".sets-prompt")).toHaveCSS("font-size", "15px");
  const modal = page.getByRole("dialog");
  const progress = page.locator(".sets-progress");
  await expect(answer).toBeVisible();
  await expect(row).toContainText("待复核");
  await expect(row).toContainText("AI 生成");
  const before = await progress.innerText();
  const charts = page.locator(".sets-overview-charts");
  await expect(charts.getByRole("heading")).toHaveText(["业务场景", "任务难度", "风险标签"]);
  const turns = page.getByRole("region", { name: "历史对话轮数" });
  await expect(turns.getByRole("img", { name: /^历史对话轮数分布/ })).toHaveAccessibleName(
    /历史对话轮数分布，0 轮，\d+ 条，占 \d+%/,
  );
  const axis = turns.locator("svg text").filter({ hasText: /^\d+ 轮$/ });
  if (count === 93) {
    await expect(axis).toHaveText(["0 轮", "1 轮", "5 轮", "10 轮", "20 轮"]);
    const long = turns.getByRole("button", { name: /^20 轮/ });
    await long.click();
    await expect(long).toHaveAttribute("aria-pressed", "true");
    await expect(table.locator("tbody tr")).toHaveCount(1);
    await expect(table).toContainText("历史 20 轮");
    await long.press("Enter");
  }
  const one = turns.getByRole("button", { name: /^1 轮/ });
  const inherited = await table.locator("tbody tr").filter({ hasText: "历史 1 轮" }).count();
  await expect(one).toHaveAccessibleName(new RegExp("^1 轮，" + inherited + " 条"));
  await one.press("Enter");
  await expect(table.locator("tbody tr")).toHaveCount(inherited);
  await expect(table.locator("tbody tr").filter({ hasText: "历史 1 轮" })).toHaveCount(inherited);
  await one.press("Enter");
  await expect(table.locator("tbody tr")).toHaveCount(count);
  const difficulty = charts.getByRole("button", { name: /L1 原子任务/ });
  const n = Number(await difficulty.locator("strong").innerText());
  await difficulty.press("Enter");
  await expect(table.locator("tbody tr")).toHaveCount(n);
  await expect(progress).toContainText("匹配 " + n + " / " + count);
  await difficulty.press("Enter");
  await expect(table.locator("tbody tr")).toHaveCount(count);
  await page.locator(".sets-overview > summary").press("Enter");
  await expect(charts).toBeHidden();
  await page.locator(".sets-overview > summary").press("Enter");
  await expect(charts).toBeVisible();
  for (const width of [1112, 1280, 1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await checkLayout(page);
    await expect(row.locator(".sets-prompt")).toHaveCSS(
      "font-size",
      width === 390 ? "16px" : "15px",
    );
    const overflow = await charts
      .or(turns)
      .locator(".sets-bars, .eval-bucket, .eval-bucket > span:first-child, .sets-turn-chart")
      .evaluateAll((nodes) =>
        nodes.filter((node) => node.scrollWidth > node.clientWidth).map((node) => node.textContent),
      );
    expect(overflow).toEqual([]);
    await expect
      .poll(async () => {
        const hits = await turns
          .getByRole("button")
          .evaluateAll((items) => items.map((el) => el.getBoundingClientRect()));
        const labels = await axis.evaluateAll((items) =>
          items.map((el) => el.getBoundingClientRect()),
        );
        return (
          hits.length === labels.length &&
          hits.every(
            (hit, i) =>
              hit.width >= 44 &&
              hit.height >= 44 &&
              Math.abs(hit.x + hit.width / 2 - labels[i].x - labels[i].width / 2) < 3,
          )
        );
      })
      .toBe(true);
    await review.press("Enter");
    await expect(modal.getByText("判定理由", { exact: true })).toBeVisible();
    await expect(modal).toContainText("经营指标快查（SC-01）");
    await expect(modal.getByLabel("我的独立判断")).toHaveCount(0);
    await checkLayout(page);
    const pass = modal.getByRole("button", { name: "复核通过" });
    if (await pass.isEnabled()) {
      page.once("dialog", (d) => d.dismiss());
      await pass.press("Enter");
      await expect(modal).toBeVisible();
    }
    await modal.getByRole("button", { name: "修订预期" }).press("Enter");
    await expect(modal.getByRole("textbox", { name: "二级场景", exact: true })).toHaveValue(
      "SC-01",
    );
    await page.keyboard.press("Escape");
    await expect(modal).toHaveCount(0);
    await expect(review).toBeFocused();
    await expect(progress).toHaveText(before);
  }
  await page.getByLabel("标注或复核状态").selectOption({ label: "待复核" });
  await expect(answer).toBeVisible();
  await expect(table.getByText("独立作答", { exact: true })).toHaveCount(0);
  await page.reload();
  await expect(progress).toHaveText(before);
  await expect(row).toContainText("待复核");
});

test("测试集仅展示汇总分布，切换回验证集才展示题目和复核操作", async ({ page }) => {
  await loginForSets(page);
  await page.goto(root + "#sets");
  await expect(page.getByRole("heading", { name: "评测集", exact: true })).toBeVisible();
  const jev = page.getByRole("link", { name: /JEV 意图分流.*(?:150|153) 条样本/ });
  if (!prepareFixture) test.skip(!(await jev.count()), "需在专用库补充 60 条隔离占位样本。");
  const count = /(?:93|153) 条样本/.test(await jev.innerText()) ? 93 : 90;
  await jev.press("Enter");
  const group = page.getByRole("group", { name: "样本分组" });
  const table = page.locator(".sets-table");
  await expect(table.locator("tbody tr")).toHaveCount(count);
  await group.getByRole("button", { name: "测试集 60" }).press("Enter");
  const dist = page.getByRole("region", { name: "测试集分布" });
  await expect(dist).toContainText("待复核 60");
  await expect(dist.locator(".sets-ring")).toContainText("60 条");
  await expect(table).toHaveCount(0);
  await expect(page.locator(".sets-toolbar,.sets-actions,.sets-answer,.sets-prompt")).toHaveCount(
    0,
  );
  await expect(dist.locator("details, summary, button")).toHaveCount(0);
  const turns = dist.getByRole("region", { name: "历史对话轮数" });
  await expect(turns.getByRole("img", { name: /^历史对话轮数分布/ })).toHaveAccessibleName(
    /轮，\d+ 条，占 \d+%/,
  );
  await expect(
    turns
      .locator("svg text")
      .filter({ hasText: /^\d+ 条$/ })
      .first(),
  ).toBeVisible();
  const headings = [
    "业务场景",
    "任务难度",
    "风险标签",
    "业务域",
    "记忆依赖",
    "环境条件",
    "历史对话轮数",
  ];
  for (const width of [1440, 1090, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(dist.getByRole("heading")).toHaveText(headings);
    await expect(dist.locator(".sets-legend small").first()).toHaveText(/%$/);
    const clipped = await dist
      .locator("section, .sets-bars, .eval-bucket, .sets-legend, .sets-turn-chart")
      .evaluateAll(
        (nodes) =>
          nodes.filter(
            (node) => node.scrollWidth > node.clientWidth || node.scrollHeight > node.clientHeight,
          ).length,
      );
    expect(clipped).toBe(0);
    await checkLayout(page);
  }
  await group.getByRole("button", { name: "验证集 " + count }).press("Enter");
  await expect(table.locator("tbody tr")).toHaveCount(count);
  await expect(table).not.toContainText("隔离测试专用占位题");
  await expect(table.locator(".sets-actions").first()).toBeVisible();
});
