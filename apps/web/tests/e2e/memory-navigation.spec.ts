import { expect, test, type Locator, type Page } from "@playwright/test";

const workspace = "/t/99500000-0000-4000-8000-000000000010/w/99500000-0000-4000-8000-000000000020";
const admin = workspace + "/admin/memory";
const removed = ["artifacts", "templates", "files", "processing"];

// 只通过键盘移动焦点，防止用程序化聚焦绕过弹层和隐藏导航。
async function activate(locator: Locator, key = "Tab") {
  await expect(locator).toBeVisible();
  // 真实资产列表加入了操作按钮。按实际控件数限制轮询，避免固定次数在长页中途终止。
  const controls = locator
    .page()
    .locator("button,a[href],input,select,textarea,summary,[tabindex]");
  // 总览的资产行会异步到达。走完首轮时再计数一次，保证测试有上界。
  const initial = await controls.count();
  let limit = initial + 2;
  for (let i = 0; i < limit; i++) {
    if (i === initial) limit = Math.max(limit, (await controls.count()) + 2);
    if (await locator.evaluate((el) => document.activeElement === el)) break;
    await locator.page().keyboard.press(key);
  }
  await expect(locator).toBeFocused();
  await locator.page().keyboard.press("Enter");
}

async function login(page: Page, loginName = "teaching.admin") {
  const result = await page.request.post("/api/web/v1/auth/login", {
    headers: { origin: "http://127.0.0.1:" + (process.env.WEB_TEST_PORT ?? 8110) },
    data: { loginName, password: process.env.WEB_TEST_PASSWORD },
  });
  expect(result.status()).toBe(200);
}

async function verifyGovernance(page: Page) {
  await expect(page).toHaveURL(/\/admin\/memory\/overview$/);
  await expect(page.locator("#main-content .module-placeholder")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "记忆效果" })).toBeVisible();
  for (const leaf of removed)
    await expect(page.locator('a[href$="/admin/memory/' + leaf + '"]')).toHaveCount(0);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
  ).toBeLessThanOrEqual(0);
  await page.screenshot({ path: test.info().outputPath("overview.png"), animations: "disabled" });
}

// 个人入口已经开放。仍检查菜单路径与刷新行为，避免误将治理占位页当作个人管理页。
async function verifyPersonal(page: Page) {
  const main = page.locator("#main-content");
  await expect(page).toHaveURL(/\/settings\/memory$/);
  await expect(main.getByRole("heading", { name: "我的记忆", exact: true })).toBeVisible();
  await expect(main.locator(".module-placeholder")).toHaveCount(0);
  await expect(main.getByRole("button", { name: "新增记忆" })).toBeVisible();
  await expect(main.getByRole("searchbox", { name: "搜索记忆" })).toBeVisible();
  await expect(main.getByRole("switch", { name: "自动提炼记忆" })).toBeVisible();
  expect(
    await main.evaluate(() => document.documentElement.scrollWidth - innerWidth),
  ).toBeLessThanOrEqual(0);
  await page.screenshot({
    path: test.info().outputPath("memory.png"),
    animations: "disabled",
  });
}

for (const width of [1440, 390]) {
  test.describe("记忆入口 " + width, () => {
    test.use({ viewport: { width, height: width === 390 ? 844 : 1000 }, reducedMotion: "reduce" });
    test("AC-04 业务成员可以查看个人记忆入口", async ({ page }) => {
      await login(page, "teaching.analyst");
      await page.goto("/settings/memory");
      await verifyPersonal(page);
      await page.goto(admin + "/memories");
      await expect(page.locator(".module-placeholder")).toHaveCount(0);
    });
    test("AC-04 管理页签、个人菜单与开放课次", async ({ page }) => {
      const requests: string[] = [];
      page.on("request", (request) => {
        if (
          /^\/(?:internal\/v1|api(?:\/web\/v1)?)\/memory(?:\/|$)/.test(
            new URL(request.url()).pathname,
          )
        )
          requests.push(request.method());
      });
      await login(page);
      await page.goto(admin);
      await verifyGovernance(page);
      const tabs = page.getByRole("navigation", { name: "管理页签" });
      await expect(tabs.getByRole("link")).toHaveText(["总览与资产", "全链路观测", "异常与改进"]);
      for (const name of ["全链路观测", "异常与改进"]) {
        const tab = tabs.getByRole("link", { name });
        await activate(tab);
        await expect(tab).toHaveAttribute("aria-current", "page");
        await page.reload();
        await expect(tab).toHaveAttribute("aria-current", "page");
      }
      if (width === 390) await activate(page.getByRole("button", { name: "展开导航" }));
      const sidebar = page.getByRole("navigation", { name: "二级导航" });
      await activate(sidebar.getByRole("link", { name: "记忆与资产" }));
      await verifyGovernance(page);
      // 纯导航不能产生写入。
      expect(requests.length).toBeGreaterThan(0);
      expect(requests.every((m) => m === "GET")).toBe(true);
      if (width === 390) await activate(page.getByRole("button", { name: "展开导航" }));
      await activate(page.getByRole("button", { name: "个人菜单" }));
      await activate(page.getByRole("menuitem", { name: "我的记忆" }), "ArrowDown");
      await verifyPersonal(page);
      await page.reload();
      await verifyPersonal(page);
    });
  });
}

test("L32 回归 已移除的四个地址不再打开占位页", async ({ page }) => {
  await login(page);
  for (const leaf of removed) {
    await page.goto(admin + "/" + leaf);
    await expect(page.getByText("页面不存在", { exact: true })).toBeVisible();
    await expect(page.locator(".module-placeholder")).toHaveCount(0);
  }
});
