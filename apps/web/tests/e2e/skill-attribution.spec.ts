import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import type { components } from "../../src/generated/api";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { DurableAnalysisFixture, fixtureProviderId } from "./durable-analysis.fixture";

const id = (n: number) => "99500000-0000-4000-8000-" + String(n).padStart(12, "0");
const tenantId = id(10);
const workspaceId = id(20);
const workspace = "/t/" + tenantId + "/w/" + workspaceId;
const skill = {
  id: "builtin:anomaly_attribution",
  title: "经营异动多维归因诊断",
  slashCommand: "/attribution",
  summary: "按口径锁定、公式树拆解、结构错觉排查与跨源文档验真执行深度归因",
  recommendedTools: ["query_metric", "python_analysis"],
};

// 同一 Worker 内按身份复用真实登录会话，避免批量视口用例耗尽登录频率配额。
// 浏览器上下文和视图版本仍逐用例建立，不把会话写入文件。
const sessions = new Map<string, Awaited<ReturnType<ReturnType<Page["context"]>["cookies"]>>>();
async function login(page: Page, pageId: string, actor: "admin" | "analyst" | "platform") {
  const origin = "http://127.0.0.1:" + (process.env.WEB_TEST_PORT ?? 8110);
  const cookies = sessions.get(actor);
  if (cookies) {
    await page.context().addCookies(cookies);
  } else {
    const login = await page.request.post("/api/web/v1/auth/login", {
      headers: { origin },
      data: { loginName: "teaching." + actor, password: process.env.WEB_TEST_PASSWORD },
    });
    expect(login.status()).toBe(200);
    sessions.set(actor, await page.context().cookies());
  }
  const session = await page.request.get(
    "/api/web/v1/session?" + new URLSearchParams({ pageId, tenantId, workspaceId }),
  );
  expect(session.status()).toBe(200);
  const revision = session.headers()["x-compass-view-revision"];
  expect(revision).toBeTruthy();
  const headers = { "X-Compass-View-Revision": revision, "Cache-Control": "no-store" };
  const get = (path: string, json: unknown) =>
    page.route("**/api/" + path + "?**", (route) => route.fulfill({ headers, json }));
  return { revision, get, headers };
}

async function analysis(page: Page, mode: "normal" | "empty" | "fault" | "multiple" = "normal") {
  const { revision, get, headers } = await login(page, "analysis-new", "admin");
  const model = new DurableAnalysisFixture(page, revision);
  await model.install();
  const supported = { state: "supported", reason: "UI fixture" };
  await get("web/v1/models/available", {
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
  await get("mcp/connections", { items: [] });
  await get("web/v1/analysis/prompt-starters", {
    generation: 1,
    default_choice: null,
    tool_description: null,
  });
  const items = mode === "empty" ? [] : [skill];
  if (mode === "multiple") {
    for (const n of [1, 2])
      items.push({
        ...skill,
        id: "builtin:helper_" + n,
        slashCommand: "/help-" + n,
        title: "辅助技能 " + n,
      });
  }
  if (mode === "fault") {
    await page.route("**/api/web/v1/analysis/skills?**", (route) =>
      route.fulfill({
        status: 503,
        headers,
        json: { error: { code: "unavailable", message: "技能暂不可用" } },
      }),
    );
  } else await get("web/v1/analysis/skills", { items });
  await page.goto(workspace + "/analysis");
  await expect(page.getByLabel("选择 Chat 主模型")).toBeEnabled();
  const input = page.getByLabel("分析问题");
  await expect(input).toBeEditable();
  return { model, input, headers };
}

// 用 Tab 检查真实焦点顺序，避免直接 focus 掩盖焦点陷阱。
async function reach(target: Locator) {
  await expect(target).toBeVisible();
  await expect(target).toBeEnabled();
  for (let n = 0; n < 70; n++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await target.page().keyboard.press("Tab");
  }
  await expect(target).toBeFocused();
}

async function capture(name: string, target: Locator) {
  await expect(target).toBeVisible();
  await target.scrollIntoViewIfNeeded();
  await target
    .page()
    .screenshot({ path: test.info().outputPath(name + ".png"), animations: "disabled" });
  const box = await target.evaluate((el) => {
    const { left, right } = el.getBoundingClientRect();
    return {
      left,
      right,
      width: window.innerWidth,
      document: document.documentElement.scrollWidth,
    };
  });
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(box.width + 1);
  expect(box.document).toBeLessThanOrEqual(box.width);
}

async function activate(target: Locator, key = "Enter") {
  await reach(target);
  await target.page().keyboard.press(key);
}

type S = components["schemas"];

const digest = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
const removed =
  "当前账号无法读取这份技能产物。请联系工作区管理员确认产物关联指标、数据连接或文档的读取权限。";
const ref = "references/gross_margin_mix_tree.md";
const raw: [string, string, S["PublicArtifact"]["mediaType"], string, Buffer][] = [
  [
    "attribution.md",
    "归因报告",
    "text/markdown",
    "report",
    Buffer.from("## 经营诊断结论\n\n主因是**结构移位**，不支持全线降价假设。"),
  ],
  [
    "mix.csv",
    "贡献度明细",
    "text/csv",
    "table",
    Buffer.from('品类,贡献\n"外套,夹克",-1.69\n其他品类,-0.86\n'),
  ],
  [
    "mix.json",
    "结构视图",
    "application/json",
    "snapshot",
    Buffer.from('{"外套":-1.69,"其他品类":-0.86}'),
  ],
  [
    "mix.png",
    "拆解瀑布图",
    "image/png",
    "chart",
    Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
      "base64",
    ),
  ],
];
const files = raw.map(([name, title, mediaType, artifactRole, bytes], n) => {
  const value: S["PublicArtifact"] = {
    name,
    title,
    mediaType,
    artifactRole,
    id: id(2930 + n),
    skillId: skill.id,
    skillTitle: skill.title,
    skillGeneration: 14,
    byteSize: bytes.length,
    sha256: digest(bytes),
    stepId: id(2999),
    toolCallId: "python_aggregate",
  };
  return { value, bytes };
});

async function closeDialog(target: Locator) {
  await target.page().keyboard.press("Escape");
  await expect(target.page().getByRole("dialog")).toBeHidden();
  await expect(target).toBeFocused();
}

// 用持久协议的真实快照恢复执行节点和 4 份文件，下载流由浏览器夹具单独控制。
async function restored(page: Page) {
  const { model, input, headers } = await analysis(page);
  const response = { mode: "ok", reads: 0 };
  let resolveGate = () => {};
  const gate = new Promise<void>((resolve) => {
    resolveGate = resolve;
  });
  await page.route("**/api/web/v1/analysis/runs/*/artifacts/**", async (route) => {
    const url = new URL(route.request().url());
    const file = files.find(({ value }) => url.pathname.endsWith("/" + value.id));
    if (!file) return route.fallback();
    response.reads++;
    if (response.mode === "hold") await gate;
    if (response.mode === "denied")
      return route.fulfill({ headers, status: 403, json: { error: { code: "forbidden" } } });
    const body = Buffer.from(file.bytes);
    if (response.mode === "corrupt") body[0] ^= 1;
    return route.fulfill({ headers, contentType: file.value.mediaType, body });
  });
  model.holdNext();
  await input.fill("为什么上期净毛利率下滑");
  await input.press("Enter");
  await expect.poll(() => model.runs.size).toBe(1);
  const events = [
    ["已加载内置技能：" + skill.title, "代次 g14 · 联动工具 query_metric、python_analysis"],
    ["查阅技能参考：毛利率结构分解", "代次 g14 · 联动工具 query_metric、python_analysis"],
    ["技能完成度提示补充核查：跨源事件", "关联产物 0 份"],
    ["技能完成度核验通过", "关联产物 4 份"],
  ];
  events.forEach(([title, summary], n) =>
    model.publishExecution({
      id: id(2910 + n),
      revision: 1,
      status: "completed",
      title,
      summary,
      display: { policy: "summary" },
      startedAtMs: n * 10,
      endedAtMs: n * 10 + 5,
      ...(n < 2
        ? { kind: "tool", origin: { kind: "builtin", toolName: "load_skill" } }
        : { kind: "skill", skill: { name: skill.title, version: "g14", stage: "load" } }),
    }),
  );
  const run = Array.from(model.runs.values())[0];
  for (const { value } of files)
    run.objects[value.id] = { kind: "artifact", objectId: value.id, revision: 1, value };
  model.finishInteractive();
  await expect(page.locator(".analysis-process-toggle")).toContainText("已完成");
  await page.reload();
  await expect.poll(() => model.snapshotReads).toBeGreaterThan(0);
  return { response, resolveGate };
}

// 选取正文、按钮和卡片提示以实测颜色计算 WCAG 对比度。透明背景沿父级查找。
async function contrast(target: Locator) {
  const ratio = await target.evaluate((el) => {
    const luminance = (color: string) => {
      const rgb = (color.match(/[\d.]+/g) ?? []).slice(0, 3).map((v) => {
        const c = Number(v) / 255;
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
    };
    let root = el;
    while (root.parentElement && getComputedStyle(root).backgroundColor === "rgba(0, 0, 0, 0)")
      root = root.parentElement;
    const bg = luminance(getComputedStyle(root).backgroundColor);
    const fg = luminance(getComputedStyle(el).color);
    return (Math.max(bg, fg) + 0.05) / (Math.min(bg, fg) + 0.05);
  });
  expect(ratio).toBeGreaterThanOrEqual(4.5);
}

async function context(page: Page, admin: boolean) {
  const { get, headers } = await login(
    page,
    admin ? "admin-contextops" : "my-contextops",
    admin ? "platform" : "analyst",
  );
  const stats: S["ContextSkillsOverview"] = {
    activations: 4,
    artifactCount: 8,
    avgSkillTokenRate: 0.21,
    firstPassRate: 0.75,
    funnel: [6, 4, 3, 3],
    triggers: { slash_manual: 1, scene_hinted: 1, model_auto: 2 },
    layerTokens: [100, 1600, 300],
    layerBytes: [400, 6400, 1200],
    skills: [
      {
        id: skill.id,
        artifacts: 8,
        avgMs: 2400,
        avgSteps: 6.5,
        avgTokens: 3000,
        cacheRate: 0.63,
        retries: 1,
        runs: 4,
      },
      {
        id: "none",
        artifacts: 0,
        avgMs: 820,
        avgSteps: 2,
        avgTokens: 1000,
        cacheRate: 0.11,
        retries: 0,
        runs: 2,
      },
    ],
    issues: [
      { runId: id(2920), stepId: id(2922), reason: "补证", scene: "SC-03" },
      { runId: id(2921), stepId: id(2923), reason: "误触发", scene: "SC-04" },
    ],
  };
  const empty: S["ContextSkillsOverview"] = {
    activations: 0,
    artifactCount: 0,
    avgSkillTokenRate: 0,
    firstPassRate: 0,
    funnel: [0, 0, 0, 0],
    triggers: {},
    layerTokens: [0, 0, 0],
    layerBytes: [0, 0, 0],
    skills: [],
    issues: [],
  };
  const step: S["ContextNode"] = {
    track: "input",
    phase: "work",
    turn: 1,
    label: "旧节点",
    step_id: id(2950),
    stage: "compile",
    status: "compiled",
    duration_ms: 25,
    start_ms: 0,
    blocked: 0,
    redacted: 0,
    tokens: 400,
    decisions: [],
    funnel: {},
    sources: {},
    prompt_generation: 13,
    semantic_version: null,
    snapshot_ref: null,
    toolAssembly: null,
  };
  const trace: S["SkillTrace"] = {
    active: [skill.id],
    eligible: [skill.id],
    excluded: { "builtin:restricted": "scope_profile" },
    generation: 14,
    artifacts: 4,
    completion: "passed",
    completionRetried: true,
    triggerMode: "slash_manual",
    source: "nas",
    layerTokens: [50, 800, 150],
    layerBytes: [200, 3200, 600],
    readRefs: [ref],
    unlockedTools: ["python_analysis"],
  };
  const run = {
    run_id: id(2920),
    actor_id: id(3),
    session_id: id(2990),
    session_title: "核对净毛利率归因",
    created_at: "2026-12-01T01:00:00Z",
    status: "completed",
    scene_id: "SC-03",
    policy_digest: "sample-policy",
    step_count: 2,
    duration_ms: 2400,
    tokens: 5000,
    compressed: false,
    drop_rate: null,
    blocked: 0,
    trace_id: null,
    failures: [],
    outcome: "text",
  };
  await get("web/v1/contextops/overview", {
    run_count: 6,
    session_count: 6,
    actors: admin ? [id(3)] : [],
    policies: [],
    scenes: [run.scene_id],
    duration: null,
    avg_turns: 2,
    min_turns: 2,
    max_turns: 2,
    avg_search_turns: 1,
    drop_rate: null,
    compressed_success: null,
    uncompressed_success: null,
    failures: {},
    security: {},
    source_tokens: {},
    preparation_ratio: null,
    terminal_outcome_counts: { text: 6 },
    turn_completion_breakdown: { completed: 6 },
  });
  await get("web/v1/contextops/runs", { runs: [run], total: 1, next_cursor: null });
  await get("web/v1/contextops/runs/" + run.run_id + "/flow", {
    run,
    langfuse_url: null,
    // 首步无技能历史信息。异常快捷入口应定位第二步，避免只打开默认节点。
    nodes: [
      step,
      {
        ...step,
        turn: 2,
        label: "技能补查",
        step_id: id(2922),
        start_ms: 50,
        prompt_generation: 14,
        skillTrace: trace,
      },
    ],
  });
  const queries: URLSearchParams[] = [];
  await page.route("**/api/web/v1/contextops/skills?**", (route) => {
    const query = new URL(route.request().url()).searchParams;
    queries.push(query);
    return route.fulfill({ headers, json: query.get("window") === "7d" ? empty : stats });
  });
  await page.goto(workspace + (admin ? "/admin/contextops" : "/analysis/contextops"));
  await expect(page.getByText("未启用渐进式技能记录")).toBeVisible();
  const tab = page.getByRole("button", { name: "Skill 观测" });
  await activate(tab);
  await expect(tab).toBeInViewport({ ratio: 1 });
  return queries;
}

for (const width of [1440, 390]) {
  test.describe("内置技能 · " + width + "px", () => {
    test.use({ viewport: { width, height: 844 } });

    test("AC-02 可见性裁剪后仍能选择目标命令", async ({ page }) => {
      const { input } = await analysis(page, "empty");
      await reach(input);
      await page.keyboard.type("/");
      const options = page.getByRole("listbox").getByRole("option");
      await expect(options).toHaveCount(1);
      await expect(options).toHaveText([/\/goal/]);
      await page.keyboard.press("Enter");
      await expect(input).toHaveValue("/goal ");
      await input.fill("/");
      await page.keyboard.press("Escape");
      await expect(page.getByRole("listbox")).toBeHidden();
      await expect(input).toBeFocused();
    });

    test("AC-02 目录异常可恢复且不抢占长期目标命令", async ({ page }) => {
      const { input, headers, model } = await analysis(page, "fault");
      await input.fill("/att");
      await expect(page.getByText("技能读取失败，请重试。")).toBeVisible();
      await input.fill("/");
      await expect(page.getByRole("listbox").getByRole("option")).toHaveText([/\/goal/]);
      await input.fill("");
      await page.route("**/api/web/v1/analysis/skills?**", (route) =>
        route.fulfill({ headers, json: { items: [skill] } }),
      );
      await page.reload();
      await expect(input).toBeEditable();
      await input.fill("/att");
      await expect(page.getByRole("listbox").getByRole("option")).toHaveCount(1);
      expect(model.requests).toHaveLength(0);
    });

    test("AC-02 指定上限、胶囊换行与移除后重选", async ({ page }) => {
      const { input } = await analysis(page, "multiple");
      const options = page.getByRole("listbox").getByRole("option");
      for (const command of ["/att", "/help-1"]) {
        await input.fill(command);
        await expect(options).toHaveCount(1);
        await input.press("Tab");
      }
      const chips = page.getByRole("button", { name: /移除已选技能/ });
      await expect(chips).toHaveCount(2);
      await capture("wrapped", chips.last());
      await input.fill("/");
      await expect(options).toHaveText([/\/goal/]);
      await input.press("Escape");
      await activate(chips.first(), "Delete");
      await expect(chips).toHaveCount(1);
      await input.fill("/help-2");
      await expect(options).toHaveCount(1);
      await input.press("Enter");
      await expect(chips).toHaveCount(2);
      await expect(chips.last()).toContainText("辅助技能 2");
    });

    test("AC-02 斜杠菜单、中文组词、胶囊和发送参数", async ({ page }) => {
      const { model, input } = await analysis(page);
      const menu = page.getByRole("listbox");
      const option = menu.getByRole("option").filter({ hasText: skill.slashCommand });
      const capsule = page.getByRole("button", { name: "移除已选技能：" + skill.title });
      await reach(input);
      await page.keyboard.type("/");
      await expect(menu.getByRole("option")).toHaveCount(2);
      await expect(option).toContainText(skill.title);
      await expect(option).toContainText(skill.summary);
      await expect(option.locator("kbd")).toHaveText(skill.slashCommand);
      await capture("commands", menu);
      // 页面宽度正常仍可能被菜单自己的 overflow 裁切，额外检查说明和快捷键。
      await expect(option.locator("kbd")).toBeInViewport({ ratio: 1 });
      expect(await menu.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
      expect(
        await option.locator("small").evaluate((el) => el.scrollWidth - el.clientWidth),
      ).toBeLessThanOrEqual(1);
      await contrast(option.locator("small"));
      await contrast(option.locator("strong"));
      const active = menu.locator('[aria-selected="true"]');
      const first = await active.getAttribute("id");
      expect(first).toBeTruthy();
      await page.keyboard.press("ArrowDown");
      await expect(active).not.toHaveAttribute("id", first!);
      await page.keyboard.press("ArrowDown");
      await expect(active).toHaveAttribute("id", first!);
      await page.keyboard.press("ArrowUp");
      await expect(active).not.toHaveAttribute("id", first!);
      await page.keyboard.press("Escape");
      await expect(menu).toBeHidden();

      // 组词时 Enter 属于输入法，不能发起分析或选中菜单。
      await input.fill("");
      await input.dispatchEvent("compositionstart");
      await page.keyboard.insertText("/归因");
      await expect(menu).toBeHidden();
      await input.dispatchEvent("keydown", { key: "Enter", code: "Enter", isComposing: true });
      await expect(capsule).toHaveCount(0);
      expect(model.requests).toHaveLength(0);
      await input.dispatchEvent("compositionend", { data: "归因" });
      await expect(option).toBeVisible();
      await page.keyboard.press("Tab");
      await expect(menu).toBeHidden();
      await expect(input).toHaveValue("");
      await expect(input).toBeFocused();
      await capture("selected", capsule);
      await contrast(capsule);
      await activate(capsule, "Space");
      await expect(capsule).toHaveCount(0);
      await reach(input);
      await page.keyboard.type("/att");
      await expect(menu.getByRole("option")).toHaveCount(1);
      await page.keyboard.press("Enter");
      await expect(capsule).toBeVisible();
      await expect(input).toBeFocused();
      model.holdNext();
      await page.keyboard.insertText("请分析上期净毛利率为什么下滑");
      await page.keyboard.press("Enter");
      await expect.poll(() => model.requests.length).toBe(1);
      expect(model.requests[0]).toMatchObject({
        question: "请分析上期净毛利率为什么下滑",
        constraints: { toolSelection: { skillIds: [skill.id] } },
      });
      model.publishExecution({
        id: id(2900),
        revision: 1,
        kind: "skill",
        status: "completed",
        title: "已指定技能：" + skill.title,
        skill: { name: skill.title, stage: "load", version: "g14" },
        startedAtMs: 0,
        endedAtMs: 1,
        summary: "手动指定 · 工作入口预加载",
      });
      model.release();
      const toggle = page.locator(".analysis-process-toggle");
      await expect(toggle).toContainText("已完成");
      await page.reload();
      await expect(toggle).toContainText("已完成");
      await activate(toggle);
      await expect(page.getByRole("list", { name: "执行过程" })).toContainText(
        "已指定技能：" + skill.title,
      );
    });
    test("AC-03 历史时间线与四类产物的原名下载和预览", async ({ page }) => {
      await restored(page);
      const list = page.getByRole("list", { name: "执行过程" });
      const toggle = page.locator(".analysis-process-toggle");
      await expect(toggle).toContainText("已完成");
      await activate(toggle);
      const load = list.getByRole("button", { name: /已加载内置技能：经营异动多维归因诊断/ });
      await activate(load);
      await expect(list).toContainText("代次 g14");
      await expect(list).toContainText("query_metric、python_analysis");
      await expect(list).toContainText("查阅技能参考：毛利率结构分解");
      await expect(list).toContainText("技能完成度提示补充核查：跨源事件");
      await activate(list.getByRole("button", { name: /技能完成度核验通过/ }));
      await expect(list).toContainText("关联产物 4 份");
      await expect(list).toContainText("g14 · 加载");
      await expect(list).not.toContainText("vg14");
      await capture("history", list);

      const dialog = page.getByRole("dialog");
      for (const { value } of files) {
        const card = page.getByRole("region", { name: "技能产物 " + value.name });
        await expect(card).toContainText(skill.title);
        await expect(card).toContainText(value.title!);
        await expect(card).toContainText("1 KiB");
        await contrast(card.locator("small"));
        if (value.mediaType === "image/png") {
          await expect
            .poll(() =>
              card.getByRole("img").evaluate((el) => (el as HTMLImageElement).naturalWidth),
            )
            .toBeGreaterThan(0);
        }
        await capture("card-" + value.name, card);
        const open = card.getByRole("button", { name: "预览 " + value.name });
        await activate(open);
        await expect(dialog).toBeVisible();
        if (value.mediaType === "text/markdown") {
          await expect(dialog.getByRole("heading", { name: "经营诊断结论" })).toBeVisible();
          await expect(dialog.locator("strong")).toContainText("结构移位");
        } else if (value.mediaType === "image/png") {
          await expect
            .poll(() =>
              dialog.getByRole("img").evaluate((el) => (el as HTMLImageElement).naturalWidth),
            )
            .toBeGreaterThan(0);
        } else {
          const filter = dialog.getByLabel("筛选产物");
          const table = dialog.getByRole("table");
          await expect(table).toContainText("其他品类");
          if (value.mediaType === "text/csv")
            await expect(table.getByRole("cell", { name: "外套,夹克" })).toBeVisible();
          await reach(filter);
          await page.keyboard.insertText("外套");
          await expect(table).not.toContainText("其他品类");
          await expect(table).toContainText("-1.69");
          await expect(table.getByRole("cell", { name: "-1.69" })).toBeInViewport({ ratio: 1 });
          await reach(table.locator(".."));
        }
        await capture("preview-" + value.name, dialog);
        await closeDialog(open);
        const download = card.getByRole("button", { name: "下载 " + value.name });
        await reach(download);
        const [result] = await Promise.all([
          page.waitForEvent("download"),
          page.keyboard.press("Enter"),
        ]);
        expect(result.suggestedFilename()).toBe(value.name);
        const bytes = await readFile(await result.path());
        expect(bytes.length).toBe(value.byteSize);
        expect(digest(bytes)).toBe(value.sha256);
        await expect(dialog).toBeHidden();
        await expect(download).toBeFocused();
      }
    });

    test("AC-03 加载提示、同长度损坏和撤权后禁止预览或下载", async ({ page }) => {
      const { response, resolveGate } = await restored(page);
      const dialog = page.getByRole("dialog");
      const open = page.getByRole("button", { name: "预览 attribution.md" });
      response.mode = "hold";
      await activate(open);
      try {
        await expect(dialog.getByRole("status")).toHaveText("正在校验产物完整性并读取内容…");
      } finally {
        resolveGate();
      }
      await expect(dialog).toContainText("结构移位");
      await contrast(dialog.getByRole("heading", { name: "经营诊断结论" }));
      await closeDialog(open);
      let downloads = 0;
      page.on("download", () => downloads++);
      for (const mode of ["corrupt", "denied"]) {
        response.mode = mode;
        for (const action of [open, page.getByRole("button", { name: "下载 attribution.md" })]) {
          const prior = response.reads;
          await activate(action);
          await expect(dialog.getByRole("alert")).toContainText(
            mode === "corrupt" ? "产物完整性校验失败" : removed,
          );
          expect(response.reads).toBeGreaterThan(prior);
          await expect(dialog).not.toContainText("结构移位");
          if (mode === "denied") await capture("denied", dialog);
          await closeDialog(action);
        }
      }
      expect(downloads).toBe(0);
    });
    test("AC-04 管理员窗口统计、筛选及从补证定位实际步骤", async ({ page }) => {
      const queries = await context(page, true);
      const panel = page.locator("section.cx-panel.cx-skills");
      for (const [name, value] of [
        ["Skill 激活总次数", "4"],
        ["平均技能上下文 Token 占比", "21.0%"],
        ["完成度一次核验通过率", "75.0%"],
        ["关联产物生成数", "8"],
      ]) {
        await expect(
          panel.getByRole("article").filter({ hasText: name }).locator("strong"),
        ).toHaveText(value);
      }
      for (const [label, count] of [
        ["L1 曝光", "6"],
        ["L2 激活", "4"],
        ["L3 深读", "3"],
        ["首次核验通过", "3"],
      ]) {
        await expect(panel.getByRole("progressbar", { name: label })).toHaveAttribute(
          "value",
          count,
        );
      }
      for (const value of [
        "手动指定 1",
        "场景引导 1",
        "模型自主 2",
        "1600 Token · 6400 字节 · 80.0%",
        "缓存命中 63.0%",
        "产物 8 份",
        "未激活技能",
      ]) {
        await expect(panel).toContainText(value);
      }
      await contrast(panel.getByRole("heading", { name: "渐进加载漏斗" }));
      await capture("statistics", panel);
      for (const [label, key, value] of [
        ["全部成员", "actor_id", id(3)],
        ["全部场景", "scene_id", "SC-03"],
        ["筛选技能", "skill_id", skill.id],
      ]) {
        await reach(page.getByLabel(label, { exact: true }));
        await page.keyboard.press("ArrowDown");
        await expect.poll(() => queries.at(-1)?.get(key)).toBe(value);
      }
      await activate(panel.getByRole("button", { name: "补证", exact: true }));
      await expect(panel.getByRole("button", { name: /误触发.*定位步骤/ })).toHaveCount(0);
      await activate(panel.getByRole("button", { name: /补证.*定位步骤/ }));
      const summary = page.locator("summary").filter({ hasText: "技能装配与渐进加载" });
      await activate(summary);
      const detail = summary.locator("..");
      for (const value of [
        "代次 g14",
        "slash_manual",
        "nas",
        skill.id,
        "scope_profile",
        ref,
        "python_analysis",
        "L2 · 800 Token / 3200 字节",
        "已补证",
        "产物 4 份",
      ]) {
        await expect(detail).toContainText(value);
      }
      await capture("step", detail);
    });

    test("AC-04 普通成员无成员筛选，切换时间窗显示空状态", async ({ page }) => {
      const queries = await context(page, false);
      await expect(page.getByLabel("全部成员")).toHaveCount(0);
      await expect(
        page.getByRole("heading", { name: "我的运行轨迹", exact: true, level: 2 }),
      ).toBeVisible();
      await expect(page.getByRole("heading", { name: "渐进加载漏斗" })).toBeVisible();
      await reach(page.getByRole("combobox", { name: "时间窗" }));
      await page.keyboard.press("ArrowDown");
      await expect.poll(() => queries.at(-1)?.get("window")).toBe("7d");
      expect(queries.every((q) => !q.has("actor_id"))).toBe(true);
      const message = page.getByText(
        /所选时间范围内暂无内置 Skill 激活记录。可在分析空间通过 \/\s*指定或发起复杂归因问题后查看统计。/,
      );
      await capture("empty", message);
    });
  });
}
