import { expect, test } from "@playwright/test";

const origin = `http://127.0.0.1:${process.env.WEB_TEST_PORT ?? 8110}`;

test("执行过程的来源、环境、嵌套、并行和状态在桌面与窄屏可操作", async ({ page, context }) => {
  const login = await context.request.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: {
      loginName: "teaching.admin",
      password: process.env.WEB_TEST_PASSWORD ?? "teaching-995-only-password",
    },
  });
  expect(login.status()).toBe(200);
  await page.goto("/guide#ui-execution");
  const guide = page.locator("#ui-execution");
  await expect(guide).toContainText("协议与组件示例");
  await expect(guide).toContainText("MCP · Retail 数据服务");
  await expect(guide).toContainText("Sandbox · Python");
  await expect(
    guide.locator('[data-status="running"] .analysis-loading-spinner').first(),
  ).toBeVisible();
  const branches = guide.locator(".ui-execution-parallel > li");
  const left = await branches.nth(0).boundingBox();
  const right = await branches.nth(1).boundingBox();
  expect(left && right && Math.abs(left.y - right.y) < 2 && right.x > left.x).toBeTruthy();

  const child = guide.getByRole("button", { name: /^商品贡献分析/ });
  await child.focus();
  await child.press("Enter");
  await expect(child).toHaveAttribute("aria-expanded", "false");
  await guide.getByRole("button", { name: "失败", exact: true }).click();
  await expect(child).toHaveAttribute("aria-expanded", "false");
  await expect(guide).toContainText("复核未完成");
  await child.press("Space");
  await expect(child).toHaveAttribute("aria-expanded", "true");

  await guide.screenshot({ path: "../../work/execution-nodes-desktop.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  const mobileLeft = await branches.nth(0).boundingBox();
  const mobileRight = await branches.nth(1).boundingBox();
  expect(mobileLeft && mobileRight && mobileRight.y > mobileLeft.y).toBeTruthy();
  expect(await page.locator("main").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  const result = guide.getByRole("region", { name: "调用结果摘要", exact: true });
  await result.getByRole("button", { name: "自动换行" }).click();
  expect(await result.locator("pre").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await result.getByRole("button", { name: "复制代码" }).click();
  await expect(result.getByRole("button", { name: "复制代码" })).toContainText("已复制");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('"rowCount":3');
  for (const name of ["成功", "待处理", "取消", "中断", "进行中"]) {
    await guide.getByRole("button", { name, exact: true }).click();
    await expect(child).toHaveAttribute("aria-expanded", "true");
  }
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(guide.getByRole("button", { name: /^独立口径复核/ })).toContainText("进行中");
  await guide.screenshot({ path: "../../work/execution-nodes-mobile.png" });
});
