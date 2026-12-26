import { expect, test, type Locator, type Page } from "@playwright/test";
import pg from "pg";
import { DurableAnalysisFixture, fixtureProviderId } from "./durable-analysis.fixture";
import type { components } from "../../src/generated/api";

type Schema = components["schemas"];
const fixtureId = (n: number) => `99500000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const tenantId = fixtureId(10);
const workspaceId = fixtureId(20);
const workspace = `/t/${tenantId}/w/${workspaceId}`;
const limitMessage = "单次最多手动装载 12 个扩展工具，请取消部分已选项后再选。";

// 保留真实 Web 登录与权限。只替换各页面读取的 Agent 数据及运行流，避免依赖外部模型。
async function login(page: Page, actor: "admin" | "analyst" | "platform", pageId: string) {
  const origin = `http://127.0.0.1:${process.env.WEB_TEST_PORT ?? 8110}`;
  const response = await page.request.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: { loginName: `teaching.${actor}`, password: process.env.WEB_TEST_PASSWORD },
  });
  expect(response.status()).toBe(200);
  const params = new URLSearchParams({ pageId });
  if (actor !== "platform") {
    params.set("tenantId", tenantId);
    params.set("workspaceId", workspaceId);
  }
  const session = await page.request.get(`/api/web/v1/session?${params}`);
  expect(session.status()).toBe(200);
  const revision = session.headers()["x-compass-view-revision"];
  expect(revision).toBeTruthy();
  const headers = { "X-Compass-View-Revision": revision, "Cache-Control": "no-store" };
  const respond = (path: string, json: unknown) =>
    page.route(`**/api/${path}**`, (route) => route.fulfill({ headers, json }));
  return { revision, respond, headers };
}

async function capture(page: Page, name: string, target: Locator) {
  await expect(target).toBeVisible();
  await target.scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath(`${name}.png`), animations: "disabled" });
  // 除页面宽度外还检查控件边界，避免父容器 overflow:hidden 掩盖被截断的文字。
  const layout = await target.evaluate((el) => {
    const box = el.getBoundingClientRect();
    return {
      left: box.left,
      right: box.right,
      viewport: window.innerWidth,
      width: document.documentElement.scrollWidth,
    };
  });
  expect(layout.width).toBeLessThanOrEqual(layout.viewport);
  expect(layout.left).toBeGreaterThanOrEqual(0);
  expect(layout.right).toBeLessThanOrEqual(layout.viewport + 1);
}

// 从浏览器读取实际文本色和各层背景色，按相对亮度计算正文对比度。
async function checkContrast(text: Locator) {
  const ratio = await text.evaluate((element) => {
    const rgba = (value: string) => value.match(/[\d.]+/g)!.map(Number);
    const blend = ([r, g, b, a = 1]: number[], back: number[]) =>
      [r, g, b].map((v, i) => v * a + back[i] * (1 - a));
    const luminance = (channels: number[]) => {
      const [r, g, b] = channels
        .map((c) => c / 255)
        .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
      return r * 0.2126 + g * 0.7152 + b * 0.0722;
    };
    const backgrounds: number[][] = [];
    for (let node: Element | null = element; node; node = node.parentElement)
      backgrounds.push(rgba(getComputedStyle(node).backgroundColor));
    const bg = backgrounds.reduceRight((back, color) => blend(color, back), [255, 255, 255]);
    const fg = blend(rgba(getComputedStyle(element).color), bg);
    const a = luminance(fg),
      b = luminance(bg);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  });
  expect(ratio).toBeGreaterThanOrEqual(4.5);
}

function workflow(
  n: number,
  name: string,
  status: "active" | "disabled" = "active",
): Schema["WorkflowAssetView"] {
  return {
    assetId: fixtureId(n),
    name,
    status,
    entryContract: "agent_workflow@1",
    definitionVersion: 1,
    metadataRevision: 1,
    description: null,
    parameters: null,
    scriptSource: null,
  };
}
function connection(
  n: number,
  name: string,
  total: number,
  enabled = true,
): Schema["McpConnectionView"] {
  const tools = Array.from({ length: total }, (_, i) => `lookup_${i + 1}`);
  return {
    id: fixtureId(n),
    name,
    enabled,
    revision: 1,
    max_inflight: 1,
    has_token: false,
    required: false,
    endpoint: "https://example.invalid/mcp",
    selected_tools: tools,
    tool_policies: tools.map((name) => ({ name, effect: "read_only", approval: "none" })),
  };
}

async function openChat(page: Page, actor: "admin" | "analyst") {
  const { revision, respond } = await login(page, actor, "analysis-new");
  const model = new DurableAnalysisFixture(page, revision);
  await model.install();
  const supported = { state: "supported", reason: "UI fixture" };
  await respond("web/v1/models/available?", {
    items: [
      {
        id: fixtureProviderId,
        alias: "测试模型",
        api_model: "ui-fixture",
        kind: "llm",
        capabilities: {
          sync: supported,
          stream: supported,
          tools: supported,
          thinking: supported,
          json_output: supported,
          schema_output: supported,
          reasoning_efforts: ["low"],
        },
      },
    ],
  });
  await respond("web/v1/analysis/prompt-starters?", {
    generation: 1,
    default_choice: null,
    tool_description: null,
  });
  await respond("web/v1/analysis/workflows?", {
    items:
      actor === "analyst"
        ? []
        : [
            workflow(110, "经营周报"),
            workflow(111, "异常巡检"),
            workflow(112, "停用工作流", "disabled"),
          ],
    nextCursor: null,
  });
  await respond("mcp/connections?", {
    items:
      actor === "analyst"
        ? []
        : [
            connection(120, "报表中心", 11),
            connection(121, "资料检索", 2),
            connection(122, "停用连接", 1, false),
          ],
  });
  await page.goto(workspace + "/analysis");
  await expect(page.getByLabel("选择 Chat 主模型")).toBeEnabled();
  return model;
}

// 教学分析师默认没有模型权限。仅在专用测试库临时补足调用权限，保留其普通成员身份。
async function withAnalyst(invoke: () => Promise<void>) {
  const connectionString = process.env.WEB_TEST_MIGRATION_DATABASE_URL;
  if (
    !connectionString ||
    !/^\/compass_web_test_[a-z0-9_]+$/.test(new URL(connectionString).pathname) ||
    !process.env.WEB_TEST_DATABASE_URL ||
    new URL(connectionString).pathname !== new URL(process.env.WEB_TEST_DATABASE_URL).pathname ||
    new URL(connectionString).host !== new URL(process.env.WEB_TEST_DATABASE_URL).host
  )
    throw new Error("Dedicated WEB_TEST_MIGRATION_DATABASE_URL required");
  const owner = new pg.Client({ connectionString });
  await owner.connect();
  try {
    await owner.query("SET ROLE compass_web_owner");
    // 权限和租户版本按同一条 SQL 提交，访问者不会继续复用之前的权限快照。
    const setModelAccess = (granted: boolean) =>
      owner.query(
        `WITH changed AS (
           UPDATE web.workspace_member
           SET permission_keys=CASE WHEN $2 THEN array_append(permission_keys,'models.invoke')
                                    ELSE array_remove(permission_keys,'models.invoke') END,
               version=version+1
           WHERE id=$1 AND $2 <> ('models.invoke'=ANY(permission_keys))
           RETURNING tenant_id
         )
         UPDATE web.tenant SET authz_version=authz_version+1 WHERE id IN (SELECT tenant_id FROM changed)`,
        [fixtureId(40), granted],
      );
    const result = await setModelAccess(true);
    try {
      await invoke();
    } finally {
      if (result.rowCount) await setModelAccess(false);
    }
  } finally {
    await owner.end();
  }
}

const deferredName = "workflow_8f2a9c1041d24e7b9b1c0123456789ab";
const trace = {
  authorized_count: 8,
  exposed_count: 3,
  deferred_count: 1,
  excluded_count: 4,
  permission_filtered_count: 2,
  declaration_tokens: 1240,
  declaration_bytes: 4960,
  exposed: [
    { name: "query_metric", label: "query_metric", channel: "always_on", pack: "data_base" },
    {
      name: "todo_write",
      label: "todo_write",
      channel: "scene_routed",
      pack: "deep_analysis_pack",
    },
    {
      name: "create_workflow",
      label: "create_workflow",
      channel: "user_selected",
      pack: "workflow_pack",
    },
  ],
  deferred: [deferredName],
  excluded: [
    { name: "sub_agent", reason: "scene" },
    { name: "schedule_write", reason: "role" },
    { name: "goal", reason: "stage" },
    { name: "python_analysis", reason: "budget" },
  ],
};

async function openTrace(page: Page) {
  const { respond } = await login(page, "admin", "my-contextops");
  const run = {
    run_id: fixtureId(210),
    actor_id: fixtureId(2),
    session_id: fixtureId(220),
    session_title: "经营分析",
    status: "completed",
    scene_id: "SC-03",
    duration_ms: 100,
    tokens: 5000,
    step_count: 2,
    blocked: 0,
    compressed: false,
    created_at: "2026-12-01T01:00:00Z",
    drop_rate: null,
    failures: [],
    outcome: "text",
    policy_digest: "test-policy",
    trace_id: null,
  };
  const history = { ...run, run_id: fixtureId(211), step_count: 1 };
  const node = {
    track: "input",
    step_id: fixtureId(230),
    turn: 1,
    label: "工作装配",
    stage: "compile",
    status: "compiled",
    duration_ms: 50,
    start_ms: 50,
    blocked: 0,
    redacted: 0,
    tokens: 5000,
    decisions: [],
    funnel: {},
    sources: {},
    prompt_generation: 1,
    semantic_version: null,
    snapshot_ref: null,
  };
  await respond("web/v1/contextops/overview?", {
    run_count: 2,
    session_count: 1,
    actors: [],
    policies: [],
    scenes: ["SC-03"],
    duration: null,
    avg_turns: 1,
    min_turns: 1,
    max_turns: 1,
    avg_search_turns: 0,
    drop_rate: null,
    compressed_success: null,
    uncompressed_success: null,
    failures: {},
    security: {},
    source_tokens: {},
    preparation_ratio: null,
    terminal_outcome_counts: { text: 2 },
    turn_completion_breakdown: { completed: 2 },
  });
  await respond("web/v1/contextops/runs?", { runs: [run, history], next_cursor: null });
  await respond(`web/v1/contextops/runs/${run.run_id}/flow?`, {
    run,
    langfuse_url: null,
    nodes: [
      { ...node, phase: "work", toolAssembly: trace },
      {
        ...node,
        step_id: fixtureId(231),
        label: "识别装配",
        phase: "identify",
        start_ms: 0,
        toolAssembly: {
          ...trace,
          exposed: [],
          exposed_count: 0,
          declaration_bytes: 0,
          declaration_tokens: 0,
        },
      },
    ],
  });
  await respond(`web/v1/contextops/runs/${history.run_id}/flow?`, {
    run: history,
    langfuse_url: null,
    nodes: [{ ...node, exposed_tools: ["database_query"] }],
  });
  await page.goto(workspace + "/analysis/contextops");
  return history.run_id;
}

async function openPrompts(page: Page) {
  const { respond, headers } = await login(page, "platform", "platform-promptops");
  const files = ["create_workflow", "custom"].map((name) => ({
    path: `tools/${name}.json`,
    active_epoch: 1,
    current_version: 1,
    edit_rev: 1,
    has_draft: false,
    origin: "bundled",
    used: true,
  }));
  await respond("web/v1/platform/promptops/tree?", {
    items: files,
    next_cursor: null,
    snapshot_no: 1,
    generation: 1,
  });
  await page.route("**/api/web/v1/platform/promptops/file?**", (route) => {
    const path = new URL(route.request().url()).searchParams.get("path");
    const entry = files.find((item) => item.path === path)!;
    const name = entry.path.slice(6, -5);
    const body = JSON.stringify({
      type: "function",
      function: {
        name,
        description: "基于分析过程创建可复用工作流",
        parameters: { type: "object", properties: {} },
      },
      examples: [],
    });
    return route.fulfill({
      headers,
      json: {
        ...entry,
        body,
        draft_body: null,
        draft_base_epoch: null,
        draft_base_version: null,
        contract_sha256: null,
        kind: "tool",
        retired: false,
        usages: [],
        variables: [],
        version: 1,
        governance:
          name === "custom"
            ? null
            : {
                channel: "user_selected",
                pack: "workflow_pack",
                effect: "local_artifact",
                approval: "none",
              },
      },
    });
  });
  await page.goto("/platform/promptops");
}

for (const width of [1280, 390]) {
  test.describe(`工具组装 · ${width}px`, () => {
    test.use({ viewport: { width, height: 844 } });

    test("AC-05/10 按扩展工具数拦截超限，支持键盘选择、移除和随消息提交", async ({ page }) => {
      const model = await openChat(page, "admin");
      const trigger = page.getByRole("button", { name: /^工具与扩展/ });
      const workflow = page.getByRole("checkbox", { name: /经营周报/ });
      const reports = page.getByRole("checkbox", { name: /报表中心/ });
      const lookup = page.getByRole("checkbox", { name: /资料检索/ });
      const pack = page.getByRole("checkbox", { name: /工作流编排/ });
      await expect(trigger).toHaveText("工具与扩展");
      await page.getByLabel("选择 Chat 主模型").focus();
      await page.keyboard.press("Tab");
      await expect(trigger).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(page.getByRole("checkbox", { name: /指标口径治理/ })).toBeVisible();
      await expect(page.getByRole("checkbox", { name: /Python/ })).toBeVisible();
      await expect(workflow).toBeVisible();
      await expect(reports).toBeVisible();
      await expect(page.getByText(/停用工作流|停用连接/)).toHaveCount(0);
      // 元素有尺寸也可能被导航遮住，直接验证首个分组的实际命中位置。
      const heading = page.getByText("能力组", { exact: true });
      await expect(heading).toBeInViewport({ ratio: 1 });
      expect(
        await heading.evaluate((node) => {
          const box = node.getBoundingClientRect();
          return node.contains(document.elementFromPoint(box.left + 12, box.top + 12));
        }),
      ).toBe(true);
      await capture(page, "chat-tools", pack);
      await checkContrast(page.getByText(/工作流编排/).first());
      await page.getByRole("checkbox", { name: /长任务/ }).focus();
      await page.keyboard.press("Tab");
      await expect(pack).toBeFocused();
      await page.keyboard.press("Space");
      await expect(pack).toBeChecked();
      // 一个连接带 11 个工具。能力组计入按钮数量，但不占用个人扩展名额。
      await reports.check();
      await expect(lookup).toBeDisabled();
      await expect(workflow).toBeEnabled();
      await workflow.check();
      await expect(page.getByText(limitMessage)).toBeVisible();
      await expect(page.getByRole("checkbox", { name: /异常巡检/ })).toBeDisabled();
      await expect(lookup).toBeDisabled();
      await expect(trigger).toHaveText("工具与扩展 (3)");
      await capture(page, "chat-limit", page.getByText(limitMessage));
      await reports.uncheck();
      await expect(lookup).toBeEnabled();
      await expect(page.getByText(limitMessage)).toBeHidden();
      await lookup.press("Space");
      await expect(lookup).toBeChecked();
      await page.keyboard.press("Escape");
      await expect(pack).toBeHidden();
      await expect(trigger).toBeFocused();
      await capture(page, "chat-badges", trigger);
      for (const name of [/工作流编排/, /经营周报/, /资料检索/]) {
        await page.getByRole("button", { name }).press("Enter");
      }
      await expect(trigger).toHaveText("工具与扩展");
      await trigger.click();
      for (const choice of [pack, workflow, lookup]) {
        await expect(choice).not.toBeChecked();
        await choice.check();
      }
      await page.keyboard.press("Escape");
      const input = page.getByLabel("分析问题");
      const question = "按经营周报工作流分析销售表现";
      await input.fill(question);
      await input.press("Enter");
      await expect.poll(() => model.requests.length).toBe(1);
      expect(model.requests[0]).toMatchObject({ question, tenantId, workspaceId });
      expect(model.requests[0].constraints).toHaveProperty("toolSelection", {
        packs: ["workflow_pack"],
        workflowIds: [fixtureId(110)],
        mcpServerIds: [fixtureId(121)],
      });
      await expect(page.getByRole("heading", { name: "销售表现" })).toBeVisible();
    });

    test("AC-10 普通分析师可以使用工具，隐藏指标治理并显示扩展空态", async ({ page }) => {
      await withAnalyst(async () => {
        await openChat(page, "analyst");
        await page.getByRole("button", { name: /^工具与扩展/ }).click();
        await expect(page.getByRole("checkbox", { name: /长任务/ })).toBeEnabled();
        await expect(page.getByText(/指标口径治理/)).toHaveCount(0);
        await expect(page.getByText(/暂无已启用的个人工作流/)).toBeVisible();
        const empty = page.getByText(/暂无已启用的外部连接/);
        await capture(page, "chat-member", empty);
      });
    });

    test("AC-10 ContextOps 区分三通道、规则、权限汇总、零工具与历史步骤", async ({ page }) => {
      const history = await openTrace(page);
      const summary = page.locator("summary").filter({ hasText: "工具组装决策" });
      await expect(page.getByRole("button", { name: /工作装配.*工具\s*3\/8/ })).toBeVisible();
      await expect(summary).toHaveText(
        "工具组装决策 · 授权池 8 → 本步装载 3 · 未挂载池 1 · 规则裁剪 4 · 1,240 tok",
      );
      const permission = page.getByText("权限与连接过滤：2 项（不展示未授权能力名称）");
      await expect(permission).toBeHidden();
      await summary.press("Enter");
      await expect(summary).toBeFocused();
      await expect(permission).toBeVisible();
      for (const pair of [
        /常驻.?\s*query_metric/,
        /场景.?\s*todo_write/,
        /手动.?\s*create_workflow/,
      ]) {
        await expect(page.getByText(pair)).toBeVisible();
      }
      for (const pair of [
        /sub_agent.*场景/,
        /schedule_write.*身份/,
        /goal.*阶段/,
        /python_analysis.*预算/,
      ]) {
        await expect(page.getByText(pair)).toBeVisible();
      }
      await expect(page.getByText(/4,?960\s*(B|字节)/)).toBeVisible();
      await expect(page.getByText(/24\.8%/)).toBeVisible();
      await checkContrast(permission);
      await capture(page, "context-channels", page.getByText(deferredName, { exact: false }));
      await summary.press("Space");
      await expect(permission).toBeHidden();
      await page.getByRole("button", { name: /识别装配.*工具\s*0\/8/ }).click();
      await summary.click();
      await capture(
        page,
        "context-empty",
        page.getByText("本阶段不暴露工具（阶段策略：意图识别）"),
      );
      await page.getByRole("combobox", { name: "Run" }).selectOption(history);
      const hint = page.getByText("历史运行未记录三通道组装明细，仅展示实际暴露工具列表。");
      await capture(page, "context-history", hint);
      await expect(page.getByText(/database_query/)).toBeVisible();
      await expect(page.getByText(deferredName)).toHaveCount(0);
    });

    test("AC-10 PromptOps 仅为静态工具显示只读装载与治理标签", async ({ page }) => {
      await openPrompts(page);
      await page.getByRole("button", { name: "create_workflow.json" }).press("Enter");
      const metadata = page.getByText(
        /装载与治理标签随代码 ToolSpec 发布（只读）：装载通道 手动选择 · 能力包 .+ · 副作用 .+/,
      );
      await capture(page, "prompt-governance", metadata);
      await checkContrast(metadata);
      await expect(metadata.locator("input,select,textarea,[contenteditable=true]")).toHaveCount(0);
      const description = page.getByRole("textbox", { name: "工具描述" });
      await page.getByRole("textbox", { name: "工具名称" }).focus();
      await page.keyboard.press("Tab");
      await expect(description).toBeFocused();
      await expect(description).toBeEditable();
      if (width === 390) await page.getByRole("button", { name: "查看文件树" }).press("Space");
      await page.getByRole("button", { name: "custom.json" }).click();
      await expect(page.getByRole("textbox", { name: "工具名称" })).toHaveValue("custom");
      await expect(page.getByText(/装载与治理标签/)).toHaveCount(0);
    });
  });
}
