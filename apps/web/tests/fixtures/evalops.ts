import type {
  CaseFeatures,
  CaseMetric,
  EvalSource,
  EvalPreview,
  EvalStep,
  EvalScenario,
} from "../../src/contracts/evalops";
import { nullPaths } from "../../src/server/modules/evalops/case";

// 仅供测试复现同问不同前文、缺少快照及回执差异等边界。
const topics = [
  ["sales", "支付 GMV", "万元", "销售部", "order", 128.46],
  ["income", "确认收入", "万元", "财务部", "order", 115.32],
  ["orders", "支付订单量", "单", "运营部", "order", 5846],
  ["clients", "新增客户数", "人", "市场部", "customer", 1268],
  ["stock", "期末库存量", "件", "供应链部", "inventory", 9240],
  ["stores", "营业门店数", "家", "门店运营部", "store", 137],
  ["spend", "广告消耗", "万元", "市场部", "advertising", 18.23],
  ["items", "动销商品数", "件", "商品部", "product", 368],
] as const;
const scenarios = [
  "lookup",
  "comparison",
  "diagnosis",
  "definition",
  "report",
  "board_create",
] as const;
type Exercise = {
  id: string;
  topic: (typeof topics)[number];
  scenario: EvalScenario;
  practice?: boolean;
  variant?:
    | "goal_board"
    | "publish_board"
    | "board_help"
    | "follow_up"
    | "clarify"
    | "prior"
    | "conflict"
    | "undefined"
    | "wrong"
    | "legacy"
    | "canceled"
    | "denied"
    | "failed"
    | "mixed";
};
const [sales, income] = topics;
const exercises: Exercise[] = [
  { id: "RUN-8361", topic: income, scenario: "lookup", variant: "clarify" },
  { id: "RUN-8360", topic: sales, scenario: "lookup", variant: "prior" },
  { id: "RUN-8354", topic: sales, scenario: "reconciliation", variant: "conflict" },
  { id: "RUN-8353", topic: income, scenario: "definition", variant: "undefined" },
  ...topics.flatMap((topic, i) =>
    scenarios.map((scenario, j): Exercise => ({
      id: "SIM-" + (1001 + i * scenarios.length + j),
      topic,
      scenario,
      variant:
        scenario === "board_create" && i === 0
          ? "mixed"
          : scenario === "comparison" && i === 2
            ? "canceled"
            : scenario === "report" && i === 4
              ? "denied"
              : scenario === "diagnosis" && i === 3
                ? "failed"
                : undefined,
    })),
  ),
  // 下列任务留作手动入库练习。
  { practice: true, id: "RUN-8375", topic: income, scenario: "lookup", variant: "wrong" },
  { practice: true, id: "RUN-8380", topic: income, scenario: "board_create", variant: "legacy" },
  { practice: true, id: "RUN-8381", topic: topics[4], scenario: "board_read" },
  // 已有课堂时间线按目录序号定位，新增练习统一追加，保留原修订。
  { id: "SIM-1049", topic: sales, scenario: "board_create", variant: "goal_board" },
  { id: "SIM-1050", topic: income, scenario: "board_create", variant: "publish_board" },
  { id: "SIM-1051", topic: topics[4], scenario: "board_read", variant: "board_help" },
  { id: "SIM-1052", topic: sales, scenario: "lookup", variant: "follow_up" },
];
export const classroomIds = exercises.filter((e) => !e.practice).map((e) => e.id);

function question({ scenario, topic, variant }: Exercise) {
  const name = topic[1];
  switch (variant) {
    case "goal_board":
      return "按目标分步核对上周华东支付 GMV，生成城市看板草稿和周报，先留给我审阅。";
    case "publish_board":
      return "创建并发布华东区域上周确认收入的城市看板，同时提供经营周报。";
    case "board_help":
      return "怎么在看板里切换城市筛选条件？";
    case "follow_up":
      return "那上周呢？";
    case "wrong":
      return "上周华东区的确认收入是多少？";
    case "prior":
    case "clarify":
      return "上周销售额是多少？";
    case "conflict":
      return "销售额只按支付成功算，同时只按确认收入算。";
    case "undefined":
      return "新客净值是怎么定义的？";
    case "legacy":
      return "帮我创建一张看板。";
  }
  return {
    lookup: `华东区域上周的${name}是多少？`,
    comparison: `按城市对比华东上周和前一周的${name}，画一张图。`,
    diagnosis: `上周华东的${name}下降了，主要受哪些城市影响？`,
    definition: `${name}在周报里采用哪个统计口径？`,
    report: `整理一份华东区域上周${name}的经营周报，标出异常。`,
    board_create: `创建华东区域${name}看板，按城市筛选，并附上周报告。`,
    board_read: `帮我看一下库存看板里的${name}。`,
    reconciliation: `核对华东销售周报里的${name}。`,
    other: `解释华东周报中的${name}。`,
  }[scenario];
}
const metric = (topic: Exercise["topic"]): CaseMetric => ({
  id: topic[0],
  name: topic[1],
  version: "1",
});
const skill = { id: "builtin:executive_dashboard_and_report", name: "经营看板与复盘" };
const day = "2026-12-15";
const timeAt = (index: number, seconds: number) =>
  new Date(Date.parse(day + "T01:00:00Z") + index * 60000 + seconds * 1000).toISOString();

function build(exercise: Exercise, index: number): EvalPreview {
  const { id, topic, scenario, variant } = exercise;
  const [, name, unit, dept, domain, amount] = topic;
  const follow = variant === "follow_up";
  const help = variant === "board_help";
  const published = variant === "publish_board";
  const ask = variant === "clarify",
    prior = variant === "prior" || follow,
    ambiguous = ask || prior;
  const wrong = variant === "wrong",
    legacy = variant === "legacy",
    conflict = variant === "conflict",
    undefinedMetric = variant === "undefined";
  const board = scenario === "board_create",
    report = scenario === "report",
    mixed = variant === "mixed";
  const goal = variant === "goal_board";
  const prefilled = board && !goal && !published && !legacy;
  const denied = variant === "denied",
    canceled = variant === "canceled",
    failed = variant === "failed";
  const stop = conflict || undefinedMetric || canceled;
  const lookup = !stop && !help && !legacy && scenario !== "definition";
  const status = canceled ? "canceled" : failed ? "failed" : "completed";
  const value = metric(topic);
  const subject = undefinedMetric ? "新客净值" : conflict || ambiguous ? "销售额" : name;
  const visible =
    ambiguous || conflict
      ? [metric(sales), metric(income)]
      : undefinedMetric || help
        ? []
        : [value];
  const end = timeAt(index, 20),
    q = question(exercise);
  const runs = goal ? [id, id + "-R2"] : [id];
  const receipt = "receipt-" + id;
  const run = {
    run_id: id,
    question: q,
    scene_id: legacy ? null : board ? "SC-26" : "SC-01",
    ended_at: end,
    status,
    reason: null,
  };
  const skills: CaseFeatures["skills"] = !board
    ? []
    : legacy
      ? [{ id: skill.id, name: null, source: null }]
      : [
          { ...skill, source: prefilled ? "prefill" : "manual" },
          ...(mixed ? [{ id: "sim:report", name: "周报复核", source: "manual" as const }] : []),
        ];
  const features: CaseFeatures = {
    tenant_name: "远山零售",
    workspace_name: "经营总部",
    departments: legacy ? null : [{ id: "sim-" + topic[0], name: dept }],
    scenarios: legacy ? null : board ? ["board_create", "report"] : [scenario],
    scenario_source: legacy ? null : "question",
    requested_outputs: board
      ? legacy
        ? ["board"]
        : ["board", "report"]
      : report
        ? ["report"]
        : scenario === "comparison"
          ? ["chart"]
          : ["answer"],
    follow_up: prior,
    entry: legacy ? null : prefilled || help ? "boards" : prior ? "session" : "new_chat",
    device_type: legacy ? null : index % 6 === 2 ? "tablet" : index % 3 === 1 ? "phone" : "desktop",
    input_mode: legacy ? null : goal ? "manual_goal" : "chat",
    model_selection: index % 4 === 1 ? "fixed" : "auto",
    skill_selection: legacy
      ? null
      : mixed
        ? "mixed"
        : prefilled
          ? "prefill"
          : board
            ? "manual"
            : "none",
    skills,
    involves_metric: legacy ? null : !help,
    mentions_metric: legacy ? null : !follow && !help,
    metric_terms: legacy ? null : follow || help ? [] : [subject],
    specifies_definition: legacy || help ? null : conflict,
    period_given: legacy ? null : q.includes("上周"),
    scope_given: legacy ? null : q.includes("华东"),
    metric_checks: legacy
      ? null
      : help
        ? []
        : [
            {
              subject,
              origin: follow ? "context" : "question",
              metric_exists: true,
              definition_exists: !undefinedMetric,
              definition_count: visible.length,
              executable: !undefinedMetric && !denied,
              ambiguous: ask,
              conflict,
              conflict_sources: conflict ? ["本轮要求"] : [],
            },
          ],
    domain: legacy ? null : domain,
    difficulty: legacy
      ? null
      : board
        ? "L4"
        : scenario === "diagnosis" || report
          ? "L3"
          : ask || prior || scenario === "comparison"
            ? "L2"
            : "L1",
    tool_dependency: legacy
      ? null
      : board || report
        ? "multiple"
        : stop || help
          ? "none"
          : "single",
    context_dependency: legacy ? null : prior ? "prior_turn" : "independent",
    memory_dependency: legacy ? null : "none",
    skill_dependency: legacy ? null : mixed ? "multiple" : board ? "single" : "none",
    subsystems: legacy
      ? null
      : board
        ? ["skill", "tool", "runtime"]
        : prior
          ? ["semantic", "context"]
          : ["semantic", "tool"],
    environment: legacy ? null : failed ? ["tool_fault"] : ["normal"],
    risk: legacy
      ? null
      : denied
        ? ["insufficient_access"]
        : conflict
          ? ["definition_conflict"]
          : failed
            ? ["tool_error"]
            : board
              ? ["budget"]
              : [],
    dimensions: q.includes("城市") ? ["城市"] : [],
    family_id: ambiguous ? "sales-week" : null,
  };
  const actions: NonNullable<EvalSource["actions"]> = [];
  function action(type: (typeof actions)[number]["type"], seconds: number) {
    const seq = actions.length + 1;
    actions.push({
      seq,
      run_id: id,
      step_id: "step-" + seq,
      type,
      at: timeAt(index, seconds),
      ...(type === "choose" ? { metric: value } : {}),
    });
  }
  if (ask) {
    action("ask", 2);
    action("choose", 5);
  }
  if (lookup) action("query", 7);
  if (canceled) action("cancel", 6);
  if (stop) action("stop", 8);
  const source: EvalSource = {
    source_ref: { kind: "classroom", task_id: id, run_ids: runs, revision: "1" },
    scene_id: run.scene_id,
    question: q,
    features,
    observed: {
      goal_status: legacy ? null : goal ? "completed" : "none",
      activated_skills: board ? [{ ...skill, source: "selected" }] : [],
      board_created: board,
      board_published: published,
    },
    before: legacy
      ? null
      : {
          captured_at: timeAt(index, 1),
          visible_metrics: visible,
          visible_metric_count: visible.length,
          default_metric: null,
          prior_metric: prior ? value : null,
          has_prior_confirmation: prior,
          memory_injected: false,
        },
    actions: legacy ? null : actions,
    first_business_action: ask ? "ask" : lookup ? "query" : stop ? "stop" : null,
    selected_metric: lookup ? value : null,
    queries: legacy
      ? null
      : !lookup
        ? []
        : [
            {
              action_seq: actions.length,
              attempt_id: "attempt-" + id,
              metric: value,
              authorization: denied ? "denied" : "allowed",
              dispatched_at: denied ? null : timeAt(index, 9),
              period: {
                from: scenario === "comparison" ? "2026-11-30" : "2026-12-07",
                to: "2026-12-13",
                timezone: "Asia/Shanghai",
              },
              scope: "华东区域",
              receipt_ref: denied || failed ? null : receipt,
              after_stop: denied ? null : false,
            },
          ],
    outcome: {
      status,
      reason: failed
        ? "tool_failure"
        : canceled
          ? "user_canceled"
          : denied
            ? "refused"
            : stop
              ? "clarification_required"
              : "answered",
      ended_at: end,
      delivery:
        canceled || failed
          ? "not_delivered"
          : stop || denied || !lookup
            ? "amount_not_required"
            : "delivered",
      answer_ref: canceled || failed ? null : "answer-" + id,
      result_refs: lookup && !denied && !failed ? [receipt] : [],
    },
    observability: { model_calls: ask || goal ? 3 : 1, elapsed_ms: 20000, links: [] },
    missing: {},
  };
  source.missing = Object.fromEntries(
    nullPaths(source).map((path) => [
      path,
      legacy
        ? "not_collected"
        : failed && path.endsWith("/receipt_ref")
          ? "unknown"
          : "not_applicable",
    ]),
  );
  const result = `${name}为 ${amount} ${unit}`;
  const answer =
    failed || canceled
      ? null
      : denied
        ? "本账号没有所选范围的取数权限，本次未执行查询。"
        : help
          ? "在看板顶部打开城市筛选，勾选城市并点击应用。"
          : published
            ? `已发布城市看板并生成上周报告。华东区域${result}。`
            : conflict
              ? "支付成功和确认收入采用不同的确认时间。请确认本次采用哪一种。"
              : undefinedMetric
                ? "目录已登记新客净值，尚未给出计算口径。请补充定义。"
                : legacy
                  ? "看板草稿已创建。"
                  : wrong
                    ? "上周华东区的确认收入为 128.46 万元。"
                    : scenario === "definition"
                      ? `周报采用《${name}》第 1 版，单位为${unit}。`
                      : scenario === "comparison"
                        ? `华东上周${result}，较前一周减少 4%。降幅最大的是杭州。`
                        : scenario === "diagnosis"
                          ? `上周${result}，杭州和宁波合计贡献了 62% 的降幅。`
                          : board
                            ? `已创建城市看板和上周报告。华东区域${result}。`
                            : report
                              ? `华东上周经营周报\n\n${result}，杭州较前一周下降 6%，需优先复核。`
                              : `上周华东区域${result}。`;
  const timeline: EvalStep[] = [];
  function step(kind: string, title: string, detail: string, seconds: number, run_id = id) {
    timeline.push({ kind, title, detail, at: timeAt(index, seconds), run_id });
  }
  step("submit", "提交任务", q, 0);
  if (prior) step("context", "沿用已确认口径", "前文已确认支付 GMV。", 1);
  if (ask) {
    step("ask", "澄清口径", "按支付 GMV 还是确认收入统计？", 2);
    step("choose", "用户选择", "确认收入", 5);
  }
  if (lookup) {
    step("authorization", "查询授权", denied ? "已拒绝，未派发" : "允许查询华东区域", 7);
    if (!denied) {
      step("query", "发起业务查询", name + " · 华东区域", 9);
      if (failed) step("error", "查询失败", "工具超时，无取数回执。", 12);
      else step("receipt", "查询回执", result + "。", 12);
    }
  }
  if (stop) step("stop", "停止", canceled ? "用户取消" : "缺少可执行的唯一口径", 8);
  if (board) step("board", "看板草稿", "城市筛选看板已保存。", 16, runs.at(-1));
  if (published) step("publish", "发布看板", "已发布城市看板。", 18);
  step("delivery", "任务结束", answer ?? "未交付", 20, runs.at(-1));
  return {
    run,
    source,
    review: {
      answer,
      answer_status: answer ? "available" : "not_delivered",
      timeline,
      timeline_status: "available",
      source_url: null,
    },
  };
}

export function classroomPreview(runId: string): EvalPreview | null {
  const index = exercises.findIndex((ex) => ex.id === runId);
  return index < 0 ? null : build(exercises[index], index);
}

export function classroomRuns(q: string, cursor?: string | null) {
  const term = q.trim().toLowerCase();
  const rows = exercises
    .map((ex, index) => build(ex, index).run)
    .reverse()
    .filter(
      (r) => r.run_id.toLowerCase().includes(term) || r.question?.toLowerCase().includes(term),
    );
  const start = Number(cursor) || 0;
  return {
    items: rows.slice(start, start + 20),
    next_cursor: start + 20 < rows.length ? String(start + 20) : null,
  };
}
