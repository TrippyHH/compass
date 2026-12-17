import { describe, it, expect, vi } from "vitest";
import { randomUUID } from "node:crypto";
import { classroomIds, classroomPreview, classroomRuns } from "./fixtures/evalops";
import { makeCase, validateCase } from "../src/server/modules/evalops/case";
import { submissionHeaders } from "../src/server/http/submission-snapshot";
import { goalSubmission } from "../src/client/analysis-goal-mode";

vi.mock("server-only", () => ({}));
const pool = vi.hoisted(() => ({ connect: vi.fn(), idleCount: 1, waitingCount: 0 }));
const { connect } = pool;
vi.mock("../src/server/platform/db", () => ({
  databasePool: () => pool,
}));
const meta = {
  tenant_id: randomUUID(),
  workspace_id: randomUUID(),
  case_id: randomUUID(),
  created_by: randomUUID(),
};
const fixture = (id: string) => classroomPreview(id)!.source!;
describe("候选修订 v2", () => {
  it("课堂任务唯一、批量样本和手动练习隔离", () => {
    expect(new Set(classroomIds).size).toBeGreaterThanOrEqual(50);
    const ids: string[] = [];
    let cursor: string | null = null;
    do {
      const runs = classroomRuns("", cursor);
      for (const r of runs.items) {
        const item = makeCase(fixture(r.run_id), meta);
        ids.push(item.source_ref.task_id);
        expect(item).toMatchObject({
          case_version: 1,
          schema_version: 2,
          dictionary_version: 2,
          gold: null,
          source_ref: { kind: "classroom" },
        });
        expect(item).not.toHaveProperty("review");
      }
      cursor = runs.next_cursor;
    } while (cursor);
    expect(new Set(ids).size).toBe(ids.length);
    expect(classroomIds.every((id) => ids.includes(id))).toBe(true);
    expect(classroomIds).not.toContain("RUN-8375");
    expect(classroomPreview("RUN-8375")?.review.answer).toContain("128.46");
    expect(
      classroomPreview("RUN-8375")?.review.timeline.find((t) => t.kind === "receipt")?.detail,
    ).toContain("115.32");
    expect(classroomPreview(randomUUID())).toBeNull();
  });
  it("批量练习覆盖手动 Goal、手选技能、草稿发布与不涉及指标的操作", () => {
    const samples = classroomIds.map(fixture);
    expect(new Set(samples.map((s) => s.features.skill_selection))).toEqual(
      new Set(["none", "mixed", "manual", "prefill"]),
    );
    const goal = samples.find((s) => s.features.input_mode === "manual_goal")!;
    expect(goal.source_ref.run_ids).toHaveLength(2);
    expect(goal.observed.board_published).toBe(false);
    expect(samples.some((s) => s.observed.board_published)).toBe(true);
    expect(
      samples.some(
        (s) => s.features.involves_metric === false && s.features.metric_checks?.length === 0,
      ),
    ).toBe(true);
    expect(
      samples.some(
        (s) =>
          s.features.involves_metric &&
          s.features.mentions_metric === false &&
          s.features.follow_up,
      ),
    ).toBe(true);
  });
  it("选择确认收入不回填首轮，前文已确认时直接取数", () => {
    const a = makeCase(fixture("RUN-8361"), meta),
      b = makeCase(fixture("RUN-8360"), meta);
    expect(a.question).toBe(b.question);
    expect(a.before?.prior_metric).toBeNull();
    expect(a.before?.visible_metric_count).toEqual(2);
    expect(a.actions?.map((a) => a.type)).toEqual(["ask", "choose", "query"]);
    expect(a.selected_metric?.name).toBe("确认收入");
    expect(b.before?.prior_metric?.name).toBe("支付 GMV");
    expect(b.first_business_action).toBe("query");
  });
  it("旧记录保留缺项，补未知场景不改变旧来源", () => {
    const source = fixture("RUN-8380");
    const item = makeCase(source, { ...meta, scenario: "board_create" });
    expect(item.missing["/features/skill_selection"]).toBe("not_collected");
    expect(item.features.scenario_source).toBe("product");
    expect(source.features.scenarios).toBeNull();
    expect(source.missing["/features/scenarios"]).toBe("not_collected");
    expect(() => makeCase(source, { ...meta, scenario: "bogus" })).toThrow();
    expect(() => makeCase(fixture("RUN-8361"), { ...meta, scenario: "other" })).toThrow();
  });
  it("阻止不一致的快照与跨任务引用", () => {
    const item = makeCase(fixture("RUN-8361"), meta);
    for (const override of [
      { review: { answer: "全文" } },
      { gold: {} },
      { question: " " },
      { missing: {} },
      { before: { ...item.before, visible_metric_count: 9 } },
      { actions: [{ ...item.actions![0], run_id: "unrelated" }] },
      { queries: [{ ...item.queries![0], action_seq: 1 }] },
      { features: { ...item.features, skill_selection: "mixed" } },
      {
        features: {
          ...item.features,
          metric_checks: [{ ...item.features.metric_checks![0], definition_count: 0 }],
        },
      },
      {
        features: {
          ...item.features,
          metric_checks: [{ ...item.features.metric_checks![0], conflict: true }],
        },
      },
      { features: { ...item.features, risk_scenarios: [] } },
    ])
      expect(() => validateCase({ ...item, ...override })).toThrow();
  });
});
describe("提交快照不参与业务执行", () => {
  const scope = { tenantId: meta.tenant_id, workspaceId: meta.workspace_id };
  const command = goalSubmission("原问题", {
    toolSelection: { packs: [], workflowIds: [], mcpServerIds: [], skillIds: ["a", "b"] },
  });
  const flags = { mode: "manual_goal", entry: "boards", prefilled: [true, false] };
  const request = (x: unknown) =>
    new Request("http://localhost", {
      headers: { "X-Compass-Interaction": JSON.stringify(x), "user-agent": "Mobile iPhone" },
    });
  const decoded = async (input: unknown, submit: Record<string, unknown> = command) => {
    const headers = await submissionHeaders(request(input), submit, scope, meta.created_by);
    return JSON.parse(Buffer.from(headers["X-Compass-Submission"], "base64url").toString());
  };
  it("按位置保留混合来源，客户端无权写入组织，原问题不进头", async () => {
    const release = vi.fn();
    connect.mockResolvedValueOnce({
      query: async () => ({ rows: [{ departments: [{ id: "a", name: "供应链" }] }] }),
      release,
    });
    const r = await submissionHeaders(request(flags), command, scope, meta.created_by);
    const data = Buffer.from(r["X-Compass-Submission"], "base64url").toString();
    expect(JSON.parse(data)).toMatchObject({
      departments: [{ id: "a", name: "供应链" }],
      entry: "boards",
      device_type: "phone",
      prefill_ids: ["a"],
      input_mode: "manual_goal",
    });
    expect(data).not.toContain("原问题");
    expect(release).toHaveBeenCalledWith(false);
    expect(
      await submissionHeaders(
        request({ ...flags, departments: [] }),
        command,
        scope,
        meta.created_by,
      ),
    ).toEqual({});
  });
  it("组织查询失败丢弃连接，保留可采集的提交事实", async () => {
    const release = vi.fn();
    connect.mockResolvedValueOnce({
      query: vi.fn().mockRejectedValue(new Error("timed out")),
      release,
    });
    const r = await submissionHeaders(request(flags), command, scope, meta.created_by);
    const data = JSON.parse(Buffer.from(r["X-Compass-Submission"], "base64url").toString());
    expect(data.input_mode).toBe("manual_goal");
    expect(data.departments).toBeUndefined();
    expect(release).toHaveBeenCalledWith(true);
    expect(
      await submissionHeaders(new Request("http://localhost"), command, scope, meta.created_by),
    ).toEqual({});
  });
  it("登录成员明确无部门时保留空数组，普通提问无技能时保留明确未选择", async () => {
    connect.mockResolvedValueOnce({
      query: async () => ({ rows: [{ departments: [] }] }),
      release: vi.fn(),
    });
    expect(
      await decoded(
        { mode: "chat", entry: "new_chat", prefilled: [] },
        { question: "查询上周销售额" },
      ),
    ).toMatchObject({
      departments: [],
      input_mode: "chat",
      prefill_ids: [],
      skill_sources_known: true,
    });
  });
  it("部门快照不完整时整组放弃，技能清单长度不匹配时保留未知来源", async () => {
    const invalid = [
      { id: "one", name: "华东" },
      { id: "two", name: " " },
    ];
    for (const departments of [
      invalid,
      Array.from({ length: 100 }, (_, i) => ({ id: String(i), name: "区域部门" })),
    ]) {
      connect.mockResolvedValueOnce({
        query: async () => ({ rows: [{ departments }] }),
        release: vi.fn(),
      });
      const data = await decoded({ ...flags, prefilled: [true] });
      expect(data).toMatchObject({
        input_mode: "manual_goal",
        skill_sources_known: false,
        prefill_ids: [],
      });
      expect(data.departments).toBeUndefined();
    }
  });
  it("池忙时直接跳过部门读取，不进入排队", async () => {
    connect.mockClear();
    try {
      for (const [idle, waiting] of [
        [0, 0],
        [1, 2],
      ]) {
        pool.idleCount = idle;
        pool.waitingCount = waiting;
        const data = await decoded({ ...flags, mode: "other" });
        expect(data).toMatchObject({ input_mode: "other", prefill_ids: ["a"] });
        expect(data.departments).toBeUndefined();
      }
      expect(connect).not.toHaveBeenCalled();
    } finally {
      pool.idleCount = 1;
      pool.waitingCount = 0;
    }
  });
  it("取连接超过预算后仍然提交，迟到的连接直接释放", async () => {
    const late = Promise.withResolvers<{
      query: ReturnType<typeof vi.fn>;
      release: ReturnType<typeof vi.fn>;
    }>();
    connect.mockReturnValueOnce(late.promise);
    const data = await decoded(flags);
    expect(data).toMatchObject({ input_mode: "manual_goal", prefill_ids: ["a"] });
    expect(data.departments).toBeUndefined();
    const query = vi.fn();
    const release = vi.fn();
    late.resolve({ query, release });
    await late.promise;
    expect(query).not.toHaveBeenCalled();
    expect(release).toHaveBeenCalledOnce();
  });
});
