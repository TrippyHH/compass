import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext, type Page, type Locator } from "@playwright/test";
import { DurableAnalysisFixture, fixtureProviderId } from "./durable-analysis.fixture";

const origin = "http://127.0.0.1:" + (process.env.WEB_TEST_PORT ?? "8110");
const scope = {
  tenantId: "99500000-0000-4000-8000-000000000010",
  workspaceId: "99500000-0000-4000-8000-000000000020",
};
const items = "/api/memory/items";
const settings = "/api/memory/settings";
const path = "/settings/memory";
const enabled = process.env.WEB_TEST_MEMORY === "true";
test.skip(!enabled, "仅在启用 WEB_TEST_MEMORY 的本机隔离库中执行个人记忆联测");

type Actor = { id: string; revision: string; headers: Record<string, string> };
type Memory = {
  id: string;
  memory_type: string;
  content: string;
  source_type: string;
  entity_tags: string[];
  version: number;
  valid_to: string | null;
  confidence: number;
};

async function login(api: APIRequestContext, loginName = "teaching.admin"): Promise<Actor> {
  const auth = await api.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: { loginName, password: process.env.WEB_TEST_PASSWORD },
  });
  expect(auth.status()).toBe(200);
  const session = await api.get("/api/web/v1/session", {
    params: { ...scope, pageId: "analysis-new" },
  });
  expect(session.status()).toBe(200);
  const { user, csrfToken } = await session.json();
  expect(user.loginName).toBe(loginName);
  // 登录后默认空间可能不同。通过真实会话切换，不能用伪造身份头“选中”样本。
  const headers = { origin, "X-CSRF-Token": csrfToken, "content-type": "application/json" };
  {
    const selected = await api.post("/api/web/v1/context", { headers, data: scope });
    expect(selected.status()).toBe(200);
  }
  return {
    id: user.id,
    revision: session.headers()["x-compass-view-revision"],
    headers,
  };
}

// 仅在测试进程中构造已过期和隐式样本。真实浏览器不持有内部令牌，所有页面动作经过 BFF。
async function fixture(actor: Actor, fields: Record<string, unknown>) {
  const base = process.env.MEMORY_API_URL;
  const token = process.env.MEMORY_INTERNAL_TOKEN;
  if (!base || !/^http:\/\/127\.0\.0\.1:\d+$/.test(base) || !token)
    throw new Error("需要本机 Memory 测试服务");
  const response = await fetch(base + "/internal/v1/memory/items", {
    method: "POST",
    redirect: "error",
    headers: {
      "content-type": "application/json",
      "X-Compass-Internal-Token": token,
      "X-Compass-Tenant-Id": scope.tenantId,
      "X-Compass-Workspace-Id": scope.workspaceId,
      "X-Compass-User-Id": actor.id,
    },
    body: JSON.stringify({
      scope_level: "user",
      source_run_id: randomUUID(),
      source_session_id: randomUUID(),
      ...fields,
    }),
  });
  expect(response.status).toBe(200);
  return (await response.json()) as Memory & { operation: string; superseded_id: string | null };
}

async function list(api: APIRequestContext, params: Record<string, string> = {}) {
  const response = await api.get(items, { params });
  expect(response.status()).toBe(200);
  return (await response.json()).items as Memory[];
}
async function active(api: APIRequestContext, content: string) {
  return (await list(api, { q: content })).find((m) => m.content === content);
}
async function capture(page: Page, name: string) {
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
  ).toBeLessThanOrEqual(0);
  await page.screenshot({ path: test.info().outputPath(name + ".png"), animations: "disabled" });
}
async function byKeyboard(control: Locator) {
  const page = control.page();
  for (let count = 0; count < 65; count++) {
    if (await control.evaluate((el) => document.activeElement === el)) break;
    await page.keyboard.press("Tab");
  }
  await expect(control).toBeFocused();
  await page.keyboard.press("Enter");
}
function card(page: Page, text: string) {
  return page.getByRole("article").filter({ hasText: text });
}
async function remove(api: APIRequestContext, actor: Actor, id: string) {
  const response = await api.delete(items + "/" + id, { headers: actor.headers });
  expect(response.status()).toBe(200);
}
async function automatic(api: APIRequestContext) {
  const result = await api.get(settings);
  expect(result.status()).toBe(200);
  return (await result.json()).auto_extract_enabled as boolean;
}

for (const width of [1440, 390]) {
  test.describe("个人记忆 " + width, () => {
    test.use({ viewport: { width, height: width === 390 ? 844 : 1000 }, reducedMotion: "reduce" });
    test("AC-04 个人列表筛选、编辑升格、删除、续期、自动提炼开关及刷新", async ({ page }) => {
      const api = page.request;
      const actor = await login(api, "teaching.analyst");
      const tag = "华东" + randomUUID().slice(0, 5);
      const text = "以后" + tag + "汇报先列动作清单，再给建议。";
      const changed = "以后" + tag + "汇报先列三项可执行的动作。";
      const manual = "区域快报指" + tag + "片区的周报。";
      const expired = tag + "仓库搬迁期间，核查订单履约延迟。";
      const seed = await fixture(actor, {
        memory_type: "user_preference",
        source_type: "implicit_run",
        confidence: 0.94,
        content: text,
        entity_tags: [tag],
        evidence_snippet: text,
      });
      const past = await fixture(actor, {
        memory_type: "business_exception",
        content: expired,
        source_type: "explicit",
        entity_tags: ["履约"],
        reference_time: "2025-01-01T00:00:00Z",
        valid_days: 30,
      });
      expect(seed.operation).toBe("ADD");
      expect((await list(api, { status_group: "expired" })).some((x) => x.id === past.id)).toBe(
        true,
      );
      await page.goto(path);
      const main = page.locator("#main-content");
      const toggle = main.getByRole("switch", { name: "自动提炼记忆" });
      const add = main.getByRole("button", { name: "新增记忆" });
      const dialog = page.getByRole("dialog");
      const content = dialog.getByLabel("记忆内容");
      const save = dialog.getByRole("button", { name: /^保存(记忆)?$/ });
      await expect(card(page, text)).toContainText("对话自动提炼");
      await expect(card(page, text)).toContainText("v1");
      await expect(card(page, text).getByRole("link")).toBeVisible();
      await expect(card(page, expired)).toHaveCount(0);
      await expect(toggle).toBeChecked();
      // 键盘打开，空表单不写入，取消后焦点返回按钮。
      await byKeyboard(add);
      await expect(content).toBeVisible();
      if (await save.isEnabled()) await save.press("Enter");
      await expect(dialog).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(dialog).toHaveCount(0);
      await expect(add).toBeFocused();
      await add.press("Enter");
      await content.fill(manual);
      await dialog.getByLabel("类型").selectOption("entity_alias");
      await dialog.getByLabel("标签").fill("周报");
      // 只注入一次浏览器网络错误，核对输入保留后再提交到真实服务。
      await page.route(
        "**/api/memory/items",
        async (route) => {
          if (route.request().method() === "POST") await route.abort("failed");
          else await route.continue();
        },
        { times: 1 },
      );
      await save.press("Enter");
      await expect(dialog.getByRole("alert")).toBeVisible();
      await expect(content).toHaveValue(manual);
      await expect(save).toBeEnabled();
      await capture(page, "add");
      await save.press("Enter");
      await expect(dialog).toHaveCount(0);
      await expect(card(page, manual)).toContainText("手动添加");
      const created = await active(api, manual);
      expect(created).toMatchObject({
        memory_type: "entity_alias",
        source_type: "manual_ui",
        entity_tags: ["周报"],
      });
      await capture(page, "active");
      const type = main.getByRole("combobox", { name: "记忆类型" });
      const source = main.getByRole("combobox", { name: "记忆来源" });
      const search = main.getByRole("searchbox", { name: "搜索记忆" });
      expect(
        await type
          .locator("option")
          .evaluateAll((elements) => elements.map((el) => (el as HTMLOptionElement).value)),
      ).toEqual(
        expect.arrayContaining([
          "user_preference",
          "entity_alias",
          "action_tracking",
          "decision_trace",
          "business_exception",
          "analytical_heuristic",
        ]),
      );
      await type.selectOption("user_preference");
      await expect(card(page, manual)).toHaveCount(0);
      await expect(card(page, text)).toBeVisible();
      await type.selectOption({ index: 0 });
      await expect(card(page, manual)).toBeVisible();
      await source.selectOption("implicit");
      await expect(card(page, manual)).toHaveCount(0);
      await expect(card(page, text)).toBeVisible();
      await source.selectOption({ index: 0 });
      await expect(card(page, manual)).toBeVisible();
      const tagButton = main.getByRole("button", { name: "#" + tag, exact: true }).first();
      await tagButton.press("Enter");
      await expect(card(page, text)).toBeVisible();
      await expect(card(page, manual)).toHaveCount(0);
      await capture(page, "tag");
      await tagButton.press("Enter");
      await expect(card(page, manual)).toBeVisible();
      await search.fill("区域快报");
      await expect(card(page, text)).toHaveCount(0);
      await expect(card(page, manual)).toBeVisible();
      await search.clear();
      await expect(card(page, text)).toBeVisible();
      await card(page, text).getByRole("button", { name: "编辑" }).press("Enter");
      await content.fill(changed);
      await save.press("Enter");
      await expect(dialog).toHaveCount(0);
      await expect(card(page, changed)).toContainText("手动添加");
      expect(await active(api, changed)).toMatchObject({ source_type: "manual_ui", confidence: 1 });
      await card(page, manual).getByRole("button", { name: "删除" }).press("Enter");
      await dialog.getByRole("button", { name: "取消" }).press("Enter");
      await expect(card(page, manual)).toBeVisible();
      await card(page, manual).getByRole("button", { name: "删除" }).press("Enter");
      await dialog.getByRole("button", { name: "确认删除" }).press("Enter");
      await expect(card(page, manual)).toHaveCount(0);
      expect(await active(api, manual)).toBeUndefined();
      await main.getByRole("button", { name: "已过期" }).press("Enter");
      await expect(card(page, expired)).toBeVisible();
      await expect(card(page, changed)).toHaveCount(0);
      await capture(page, "expired");
      await card(page, expired).getByRole("button", { name: "续期" }).press("Enter");
      await dialog
        .getByLabel("有效期至")
        .fill(new Date(Date.now() + 31 * 86400000).toISOString().slice(0, 10));
      await dialog.getByRole("button", { name: "确认续期" }).press("Enter");
      await expect(dialog).toHaveCount(0);
      await main.getByRole("button", { name: "生效中" }).press("Enter");
      await expect(card(page, expired)).toBeVisible();
      const renewed = await active(api, expired);
      expect(Date.parse(renewed?.valid_to ?? "")).toBeGreaterThan(Date.now());
      await toggle.press("Space");
      await expect.poll(() => automatic(api)).toBe(false);
      await page.reload();
      await expect(toggle).not.toBeChecked();
      await expect(card(page, changed)).toContainText("手动添加");
      await expect(card(page, expired)).toBeVisible();
      await capture(page, "renewed");
      await toggle.press("Space");
      await expect.poll(() => automatic(api)).toBe(true);
      // 只清理本用例创建的条目。编辑可能生成新版本，删除后检查是否有已恢复的初版。
      for (const value of [changed, text, expired]) {
        const row = await active(api, value);
        if (row) await remove(api, actor, row.id);
      }
    });
  });
}

test("AC-04 会话、来源与跨用户读写隔离", async ({ page, request }) => {
  expect((await request.get(items)).status()).toBe(401);
  const admin = await login(page.request);
  const analyst = await login(request, "teaching.analyst");
  expect(admin.id).not.toBe(analyst.id);
  const content = "个人核对范围 " + randomUUID().slice(0, 8);
  const body = { content, memory_type: "entity_alias", entity_tags: ["东区"] };
  expect((await page.request.post(items, { data: body, headers: { origin } })).status()).toBe(403);
  expect(
    (
      await page.request.post(items, {
        data: body,
        headers: { ...admin.headers, origin: "http://127.0.0.1:1" },
      })
    ).status(),
  ).toBe(403);
  for (const invalid of [
    { content: " " },
    { content: "字".repeat(501) },
    { memory_type: "unknown" },
  ]) {
    expect(
      (
        await page.request.post(items, { headers: admin.headers, data: { ...body, ...invalid } })
      ).status(),
    ).toBe(422);
  }
  for (const forged of [
    { user_id: analyst.id },
    { scope_level: "workspace" },
    { source_type: "explicit" },
  ]) {
    expect(
      (
        await page.request.post(items, { headers: admin.headers, data: { ...body, ...forged } })
      ).status(),
    ).toBe(403);
  }
  const created = await page.request.post(items, { headers: admin.headers, data: body });
  expect(created.ok()).toBe(true);
  const row = await active(page.request, content);
  expect(row?.source_type).toBe("manual_ui");
  if (!row) throw new Error("写入后在本人的列表中未找到记录");
  try {
    const headers = {
      ...analyst.headers,
      "X-Compass-User-Id": admin.id,
      "X-Compass-Tenant-Id": scope.tenantId,
      "X-Compass-Workspace-Id": scope.workspaceId,
    };
    const read = await request.get(items, { headers, params: { q: content } });
    expect(read.status()).toBe(200);
    expect((await read.json()).items).toEqual([]);
    const initial = await automatic(page.request);
    const before = await automatic(request);
    try {
      expect(
        (
          await request.put(settings, { headers, data: { auto_extract_enabled: !initial } })
        ).status(),
      ).toBe(200);
      expect(await automatic(request)).toBe(!initial);
      expect(await automatic(page.request)).toBe(initial);
    } finally {
      await request.put(settings, {
        headers: analyst.headers,
        data: { auto_extract_enabled: before },
      });
    }
    const route = items + "/" + row.id;
    const patch = await request.patch(route, { headers, data: { content: "另一用户尝试修改" } });
    const renewal = await request.patch(route, {
      headers,
      data: { reactivate: true, valid_to: new Date(Date.now() + 86400000).toISOString() },
    });
    expect(renewal.status()).toBe(403);
    const deleted = await request.delete(route, { headers });
    expect(patch.status()).toBe(403);
    expect(deleted.status()).toBe(403);
    expect(await patch.text()).not.toContain(content);
    expect(await deleted.text()).not.toContain(content);
    expect((await active(page.request, content))?.id).toBe(row.id);
    const other = await page.request.post("/api/web/v1/context", {
      headers: admin.headers,
      data: { ...scope, workspaceId: "99500000-0000-4000-8000-000000000021" },
    });
    expect(other.status()).toBe(200);
    try {
      expect(await active(page.request, content)).toBeUndefined();
      expect(
        (
          await page.request.patch(items + "/" + row.id, {
            headers: admin.headers,
            data: { content: "跨空间" },
          })
        ).status(),
      ).toBe(403);
    } finally {
      expect(
        (
          await page.request.post("/api/web/v1/context", { headers: admin.headers, data: scope })
        ).status(),
      ).toBe(200);
    }
  } finally {
    await remove(page.request, admin, row.id);
  }
});

test("AC-01/03 已记住提示仅对应当前 Run，撤销一次后旧版恢复", async ({ page }) => {
  const actor = await login(page.request);
  const revision = actor.revision;
  const supported = { state: "supported", reason: "UI fixture" };
  // 仅回放会话与模型列表。浏览器使用真实会话、真实 Memory 服务和 BFF 读写。
  await page.route("**/api/web/v1/models/available?**", (route) =>
    route.fulfill({
      headers: { "X-Compass-View-Revision": revision, "Cache-Control": "no-store" },
      json: {
        items: [
          {
            id: fixtureProviderId,
            alias: "教学模型",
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
  const replay = new DurableAnalysisFixture(page, revision);
  await replay.install();
  await page.goto("/t/" + scope.tenantId + "/w/" + scope.workspaceId + "/analysis");
  await expect(page.getByLabel("选择 Chat 主模型")).toBeEnabled();
  const tag = "汇报" + randomUUID().slice(0, 5);
  const old = await fixture(actor, {
    content: "汇报先看全国大盘",
    memory_type: "user_preference",
    source_type: "explicit",
    entity_tags: [tag],
  });
  replay.holdNext();
  await page.getByLabel("分析问题").fill("记住我只管华东区，先给动作清单");
  await page.getByRole("button", { name: "发送消息", exact: true }).press("Enter");
  await expect.poll(() => replay.runs.size).toBe(1);
  const [run] = replay.runs.values();
  const fresh = await fixture(actor, {
    content: "我只管华东区，先给动作清单",
    memory_type: "user_preference",
    source_type: "explicit",
    source_run_id: run.id,
    entity_tags: [tag],
  });
  expect(fresh).toMatchObject({ operation: "SUPERSEDE", version: 2, superseded_id: old.id });
  const undo = page.getByRole("button", { name: "撤销", exact: true });
  await expect(undo).toHaveCount(0);
  replay.release();
  await expect(undo).toBeVisible();
  await expect(page.getByText(/已记住/)).toHaveCount(1);
  await capture(page, "remembered");
  // 只拦截误写撤销。普通 DELETE 已改为主动遗忘，不能恢复前驱。
  const address = items + "/" + fresh.id + "?undo=true";
  // 暂停一次撤销请求，确认按钮进入防重复状态，再放行并核验后台恢复。
  let calls = 0;
  let release = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**" + address, async (route) => {
    if (route.request().method() === "DELETE") {
      calls++;
      await gate;
    }
    await route.continue();
  });
  await undo.press("Enter");
  try {
    await expect.poll(() => calls).toBe(1);
    await expect(undo).toBeDisabled();
    await page.keyboard.press("Enter");
    expect(calls).toBe(1);
  } finally {
    release();
  }
  await expect(page.getByText(/已恢复/)).toBeVisible();
  expect((await active(page.request, old.content))?.id).toBe(old.id);
  expect(await active(page.request, fresh.content)).toBeUndefined();
  await capture(page, "restored");
  await remove(page.request, actor, old.id);
});
