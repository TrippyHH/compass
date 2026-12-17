import { randomUUID } from "node:crypto";
import { test, expect, type BrowserContext, type Page } from "@playwright/test";
import pg from "pg";

const tenantId = "99500000-0000-4000-8000-000000000011";
const workspaceId = "99500000-0000-4000-8000-000000000022";
const scope = new URLSearchParams({ tenantId, workspaceId });
const origin = `http://127.0.0.1:${process.env.WEB_TEST_PORT ?? 8110}`;
async function login(context: BrowserContext, loginName: string) {
  const response = await context.request.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: { loginName, password: process.env.WEB_TEST_PASSWORD },
  });
  expect(response.status()).toBe(200);
}

async function openPermissions(page: Page) {
  const row = page.getByRole("row").filter({ hasText: "teaching.viewer" });
  const open = row.getByRole("button", { name: "配置权限" });
  await open.focus();
  await open.press("Enter");
  const editor = page.getByRole("dialog");
  const change = editor.getByRole("checkbox", { name: /EvalOps 管理/ });
  await expect(editor.getByText("直接授予", { exact: true })).toBeVisible();
  await expect(change).toHaveCount(0);
  await editor.getByLabel("配置范围").selectOption(workspaceId);
  await expect(change).toBeVisible();
  expect(
    await editor.locator(".dialog-body").evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBe(true);
  return { open, editor, change };
}

async function changeGrant(page: Page, enabled: boolean) {
  await page.setViewportSize(enabled ? { width: 1280, height: 900 } : { width: 390, height: 844 });
  await page.goto("/t/xinghe/admin/organization/members");
  const { open, editor, change } = await openPermissions(page);
  await expect(change).toBeEnabled();
  await expect(change).toBeChecked({ checked: !enabled });
  const members = `/api/web/v1/tenants/${tenantId}/workspaces/${workspaceId}/members`;
  const review = editor.getByRole("button", { name: "核对变更" });
  const submit = editor.getByRole("button", { name: "确认保存" });
  if (enabled) {
    await change.press("Space");
    await editor.getByRole("button", { name: "填入草稿" }).press("Enter");
    await expect(change).toBeChecked();
    await editor.getByRole("button", { name: "清空本范围常规权限" }).press("Enter");
    await expect(change).toBeChecked();
    page.once("dialog", (d) => d.accept());
    await page.keyboard.press("Escape");
    await expect(open).toBeFocused();
    await openPermissions(page);
    await expect(change).not.toBeChecked();
  }
  await change.press("Space");
  await expect(change).toBeChecked({ checked: enabled });
  if (enabled) {
    const release = Promise.withResolvers<void>();
    await page.route(
      "**" + members,
      async (route) => {
        await release.promise;
        await route.fulfill({
          status: 503,
          json: { error: { message: "暂时无法保存，请重试。" } },
        });
      },
      { times: 1 },
    );
    await review.press("Enter");
    await submit.press("Enter");
    try {
      await expect(editor.getByRole("button", { name: "处理中…" })).toBeDisabled();
      await expect(change).toBeDisabled();
    } finally {
      release.resolve();
    }
    await expect(editor.getByRole("alert")).toContainText("暂时无法保存，请重试。");
    await editor.getByRole("button", { name: "重新读取并核对" }).press("Enter");
    await expect(review).toBeEnabled();
    await expect(change).toBeChecked();
  }
  await review.press("Enter");
  await expect(editor.locator(".confirm-panel")).toContainText(
    enabled ? "新增：EvalOps 管理" : "移除：EvalOps 管理",
  );
  const result = page.waitForResponse(
    (r) =>
      r.request().method() === (enabled ? "POST" : "PUT") &&
      (enabled
        ? r.url().endsWith(members)
        : r.url().includes(members + "/") && r.url().endsWith("/permissions")),
  );
  await submit.press("Enter");
  const response = await result;
  expect(response.status()).toBe(enabled ? 201 : 200);
  await expect(editor).toHaveCount(0);
}

test("only a platform grant enables the workspace EvalOps page and revocation clears it", async ({
  browser,
  page,
  context,
}) => {
  test.setTimeout(90000);
  const connectionString = process.env.WEB_TEST_MIGRATION_DATABASE_URL;
  if (
    !connectionString ||
    !/^\/compass_web_test_[a-z0-9_]+$/.test(new URL(connectionString).pathname)
  )
    throw Error("Dedicated test database required");
  const owner = new pg.Client({ connectionString });
  const memberId = randomUUID();
  const member = await browser.newContext({
    baseURL: origin,
    viewport: { width: 1280, height: 900 },
  });
  await owner.connect();
  const assignment = async () =>
    (
      await owner.query(
        "SELECT role_key,permission_keys FROM web.workspace_member WHERE tenant_member_id=$1 AND workspace_id=$2",
        [memberId, workspaceId],
      )
    ).rows;
  try {
    await owner.query("SET ROLE compass_web_owner");
    // This new membership has no workspace bindings, roles or other permissions in this tenant.
    await owner.query(
      "INSERT INTO web.tenant_member(id,tenant_id,user_id,role_key) SELECT $1,$2,id,'member' FROM web.app_user WHERE login_name='teaching.viewer'",
      [memberId, tenantId],
    );
    await login(context, "teaching.platform");
    await login(member, "teaching.viewer");
    const initial = await context.request.get(`/api/web/v1/session?${scope}`);
    expect(initial.status()).toBe(200);
    expect((await initial.json()).capabilities).toContain("evalops.manage");
    const coverage = `/api/web/v1/evalops/coverage?kind=run&${scope}`;
    const choices = `/api/web/v1/evalops/options?kind=run&${scope}`;
    const endpoint = `/api/web/v1/evalops/cases?kind=run&${scope}`;
    expect((await member.request.get(endpoint)).status()).toBe(403);
    expect((await member.request.get(choices)).status()).toBe(403);
    expect((await member.request.get(coverage)).status()).toBe(403);
    await changeGrant(page, true);
    expect(await assignment()).toEqual([
      { role_key: "direct", permission_keys: ["evalops.manage"] },
    ]);
    const session = await (await member.request.get(`/api/web/v1/session?${scope}`)).json();
    expect(session.capabilities).toEqual(["evalops.manage"]);
    const tenantAdmin = await browser.newContext({ baseURL: origin });
    try {
      await login(tenantAdmin, "teaching.outsider");
      const tenantPage = await tenantAdmin.newPage();
      await tenantPage.goto("/t/xinghe/admin/organization/members");
      const { change } = await openPermissions(tenantPage);
      await expect(change).toBeChecked();
      await expect(change).toBeDisabled();
    } finally {
      await tenantAdmin.close();
    }
    const product = await member.newPage();
    await product.goto("/t/xinghe/w/dianshang/admin/evalops");
    await expect(product.getByRole("navigation", { name: "EvalOps 功能" })).toBeVisible();
    await expect(product.getByRole("navigation", { name: "管理页签" })).toHaveCount(0);
    await expect(product.getByRole("link", { name: "质量与发布" })).toHaveCount(0);
    await expect(
      product
        .getByRole("navigation", { name: "二级导航" })
        .getByRole("link", { name: "EvalOps", exact: true }),
    ).toHaveAttribute("aria-current", "page");
    await expect(product.locator(".breadcrumb")).toHaveText("管理与治理 / EvalOps");
    await expect(product.getByRole("link", { name: "组织设置" })).toHaveCount(0);
    expect((await member.request.get(endpoint)).status()).toBe(200);
    await product.getByRole("link", { name: "特征字典" }).click();
    await expect(product.getByText(/当前工作区暂无可见候选样本/)).toBeVisible();
    await product.getByRole("button", { name: "所属部门", exact: true }).click();
    await expect(product.getByRole("dialog")).toContainText(
      "暂无可见候选样本，入库后可查看覆盖率。",
    );
    await expect(product.getByText("当前工作区暂无可见取值。")).toBeVisible();
    await changeGrant(page, false);
    expect((await member.request.get(endpoint)).status()).toBe(403);
    expect((await member.request.get(choices)).status()).toBe(403);
    expect((await member.request.get(coverage)).status()).toBe(403);
    await expect(product.locator(".evalops")).toHaveCount(0, { timeout: 22000 });
    await expect(product.getByRole("dialog")).toHaveCount(0);
    expect(await assignment()).toEqual([{ role_key: "direct", permission_keys: [] }]);
  } finally {
    await member.close();
    await owner.query("DELETE FROM web.workspace_member WHERE tenant_member_id=$1", [memberId]);
    await owner.query("DELETE FROM web.tenant_member WHERE id=$1", [memberId]);
    await owner.end();
  }
});
