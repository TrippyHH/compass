import { expect, test, type Page } from "@playwright/test";

// 使用隔离教学库和 Agent 真实投影。避免其他 E2E 套件误连开发库。
test.skip(process.env.COMPASS_CONTEXTOPS_E2E !== "1", "需要第 26 课专用 Agent 夹具");
const origin = "http://127.0.0.1:" + process.env.WEB_TEST_PORT;
const tenantId = "99500000-0000-4000-8000-000000000010",
  workspaceId = "99500000-0000-4000-8000-000000000020";
const root = "/t/" + tenantId + "/w/" + workspaceId;
const endpoint = "/api/web/v1/contextops/";
const scope = new URLSearchParams({ tenantId, workspaceId });
async function login(page: Page, actor: string) {
  const logged = await page.request.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: { loginName: "teaching." + actor, password: process.env.WEB_TEST_PASSWORD },
  });
  expect(logged.status()).toBe(200);
  const response = await page.request.get(endpoint + "runs?" + scope);
  expect(response.status()).toBe(200);
  expect(response.headers()["cache-control"]).toContain("no-store");
  const data = await response.json();
  expect(JSON.stringify(data)).not.toContain("L26_PRIVATE_MATERIAL");
  return data.runs;
}

test("管理员从三轨、统计与安全审计下钻到快照和回放", async ({ page }, info) => {
  test.setTimeout(150000);
  const runs = await login(page, "platform");
  expect(runs.length).toBeGreaterThanOrEqual(2);
  const first = runs[0];
  const started = Date.now();
  await page.goto(root + "/admin/contextops?run=" + first.run_id);
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await expect(button("鉴权查看快照")).toBeVisible({ timeout: 40000 });
  await expect(page.getByText(first.tokens + " Token 上界", { exact: false })).toBeVisible();
  // 只有本地联调启用遥测，未启用时页面保留禁用提示。
  if (first.trace_id) {
    const trace = page.getByRole("link", { name: "在 Langfuse 中查看" });
    await expect(trace).toHaveAttribute("href", new RegExp("/traces/" + first.trace_id + "$"));
    await expect(trace).toHaveAttribute("target", "_blank");
  }
  await button("决策与安全").click();
  await expect(page.locator(".cx-decision")).toHaveCount(5);
  info.annotations.push({ type: "定位耗时", description: String(Date.now() - started) + " ms" });
  await button("原始内容(脱敏)").click();
  await expect(page.getByText(/仅在实时复核来源权限/)).toBeVisible();
  await button("来源与血缘").click();
  await expect(page.getByText(/Trace /).first()).toBeVisible();
  const search = page.getByPlaceholder("搜索节点、阶段或状态");
  await search.fill("不存在的节点");
  await expect(page.locator(".cx-node-list")).toContainText("暂无观测记录");
  await search.fill("上下文装配");
  await expect(page.locator(".cx-node-list .cx-node")).toHaveCount(1);
  await search.clear();
  await button("业务阶段分段").click();
  await button("轮次").click();
  await button("Token").click();
  await page.getByRole("button", { name: /安全与编译 ·/ }).click();
  await button("决策与安全").click();
  await expect(page.locator(".cx-decision")).toHaveCount(5);
  await page.screenshot({ path: info.outputPath("desktop.png"), fullPage: true });
  await button("鉴权查看快照").click();
  await expect(page.getByText("本次查看已记入安全审计")).toBeVisible();
  await expect(page.getByRole("dialog")).not.toContainText("13900001111");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await button("沉淀 Badcase").press("Enter");
  const title = page.getByLabel("样本标题");
  await title.fill("验证失败重试");
  // 单次网络中断，不能丢掉用户已填的信息。下一次提交走真实接口。
  await page.route("**/api/web/v1/contextops/badcases?**", (route) => route.abort(), { times: 1 });
  await button("保存样本").click();
  await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
  await expect(title).toHaveValue("验证失败重试");
  await button("保存样本").click();
  await button("局部回放").first().click();
  await button("执行局部回放").click();
  await expect(page.getByText(/Token 差值 0/)).toBeVisible();
  await page.getByLabel("输入预算").fill("64000");
  await page.getByLabel("优先保留指标口径").check();
  await button("执行局部回放").click();
  await expect(page.getByText(/新增 1/)).toBeVisible();
  await button("关闭").click();
  await button("安全与审计").click();
  await button("运行安全自检").click();
  await expect(page.getByText(/· 通过/)).toHaveCount(4);
  await expect(page.getByText("快照读取", { exact: true }).first()).toBeAttached();
  await button("只读 MCP").click();
  await button("试跑工具").click();
  await expect(page.getByRole("dialog")).toContainText("run_id");
  await button("关闭").click();
  await button("意图识别观测").click();
  await expect(page.getByText("近期意图判决")).toBeVisible();
  await button("异常与耗时观测").click();
  await page.locator(".cx-bar").filter({ hasText: "安全拦截" }).first().click();
  await expect(page.getByText(/失败环节 · 安全拦截/)).toBeVisible();
  await page.getByLabel("时间窗").selectOption("7d");
  await page.getByLabel("全部场景").selectOption("SC-02");
  await expect(button("鉴权查看快照")).toBeVisible();
});

test("成员在窄屏只看本人，伪造 actor 及管理路由无法扩权", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const rows = await login(page, "admin");
  expect(rows).toHaveLength(1);
  const denied = await page.request.get(endpoint + "security/events?" + scope);
  expect(denied.status()).toBe(403);
  const list = await page.request.get(
    endpoint + "runs?" + scope + "&actor_id=99500000-0000-4000-8000-000000000003",
  );
  expect((await list.json()).runs).toEqual(rows);
  await page.goto(root + "/analysis/contextops?run=" + rows[0].run_id);
  await expect(page.getByRole("button", { name: "鉴权查看快照" })).toBeVisible();
  await expect(page.getByRole("button", { name: "安全与审计" })).toHaveCount(0);
  await expect(page.getByLabel("全部成员")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: info.outputPath("mobile.png"), fullPage: true });
});
