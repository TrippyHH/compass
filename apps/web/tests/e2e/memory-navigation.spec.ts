import { expect, test, type Locator, type Page } from "@playwright/test";

const workspace = "/t/99500000-0000-4000-8000-000000000010/w/99500000-0000-4000-8000-000000000020";
const admin = workspace + "/admin/memory";
const removed = ["artifacts", "templates", "files", "processing"];

// 只通过键盘移动焦点，防止用程序化聚焦绕过弹层和隐藏导航。
async function activate(locator: Locator, key = "Tab") {
  await expect(locator).toBeVisible();
  for (let i = 0; i < 60; i++) {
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

async function verify(page: Page, title: string, path: string, lesson: "L33" | "L35") {
  const preview = page.locator("#main-content .module-placeholder");
  await expect(page).toHaveURL(new RegExp(path + "$"));
  await expect(preview.getByRole("heading", { name: title, exact: true })).toBeVisible();
  await expect(preview).toContainText(lesson);
  await expect(preview).not.toContainText("文件上传与处理");
  await expect(preview.getByRole("button")).toHaveCount(0);
  await expect(page.locator("#main-content")).toHaveAttribute("aria-busy", "false");
  for (const leaf of removed)
    await expect(page.locator('a[href$="/admin/memory/' + leaf + '"]')).toHaveCount(0);
  const stats = await preview.locator("p").evaluate((el) => {
    const { left, right, top, bottom } = el.getBoundingClientRect();
    return {
      left,
      right,
      top,
      bottom,
      width: innerWidth,
      height: innerHeight,
      overflow: document.documentElement.scrollWidth - innerWidth,
    };
  });
  expect(stats.left).toBeGreaterThanOrEqual(0);
  expect(stats.right).toBeLessThanOrEqual(stats.width);
  expect(stats.top).toBeGreaterThanOrEqual(0);
  expect(stats.bottom).toBeLessThanOrEqual(stats.height);
  expect(stats.overflow).toBeLessThanOrEqual(0);
  await page.screenshot({
    path: test.info().outputPath(path.split("/").at(-1) + ".png"),
    animations: "disabled",
  });
}

for (const width of [1440, 390]) {
  test.describe("记忆入口 " + width, () => {
    test.use({ viewport: { width, height: width === 390 ? 844 : 1000 }, reducedMotion: "reduce" });
    test("AC-06 业务成员可以查看个人记忆入口", async ({ page }) => {
      await login(page, "teaching.analyst");
      await page.goto("/settings/memory");
      await verify(page, "我的记忆", "/settings/memory", "L33");
      await page.goto(admin + "/memories");
      await expect(page.locator(".module-placeholder")).toHaveCount(0);
    });
    test("AC-06 管理页签、个人菜单与开放课次", async ({ page }) => {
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
      await verify(page, "记忆治理", "/admin/memory/memories", "L35");
      const tabs = page.getByRole("navigation", { name: "管理页签" });
      await expect(tabs.getByRole("link")).toHaveText(["记忆治理", "记忆候选"]);
      await activate(tabs.getByRole("link", { name: "记忆候选" }));
      await verify(page, "记忆候选", "/admin/memory/candidates", "L33");
      await expect(tabs.getByRole("link", { name: "记忆候选" })).toHaveAttribute(
        "aria-current",
        "page",
      );
      await page.reload();
      await expect(tabs.getByRole("link", { name: "记忆候选" })).toHaveAttribute(
        "aria-current",
        "page",
      );
      if (width === 390) await activate(page.getByRole("button", { name: "展开导航" }));
      const sidebar = page.getByRole("navigation", { name: "二级导航" });
      await activate(sidebar.getByRole("link", { name: "记忆与资产" }));
      await verify(page, "记忆治理", "/admin/memory/memories", "L35");
      if (width === 390) await activate(page.getByRole("button", { name: "展开导航" }));
      await activate(page.getByRole("button", { name: "个人菜单" }));
      await activate(page.getByRole("menuitem", { name: "我的记忆" }), "ArrowDown");
      await verify(page, "我的记忆", "/settings/memory", "L33");
      await page.reload();
      await expect(page.locator(".module-placeholder")).toContainText("L33");
      expect(requests).toEqual([]);
    });
  });
}

test("AC-06 已移除的四个地址不再打开占位页", async ({ page }) => {
  await login(page);
  for (const leaf of removed) {
    await page.goto(admin + "/" + leaf);
    await expect(page.getByText("页面不存在", { exact: true })).toBeVisible();
    await expect(page.locator(".module-placeholder")).toHaveCount(0);
  }
});
