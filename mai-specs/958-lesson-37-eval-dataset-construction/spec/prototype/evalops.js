const $ = (s) => document.querySelector(s);
const icons = {
  panel: "M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1M9 3v18",
  chat: "M4 4h16v13H9l-5 4zM8 9h8m-8 4h5",
  boxes: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  plug: "M8 3v5m8-5v5M5 8h14v3a7 7 0 0 1-14 0zM12 18v4",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l4 2",
  shield: "M12 2 4 5v6q0 7 8 11 8-4 8-11V5zM8 12l3 3 5-6",
  db: "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0",
  graph: "M2 12h5l3-8 4 16 3-8h5",
  file: "M5 3h10l4 4v14H5zM14 3v5h5M9 12h6m-6 4h6",
  building: "M2 21h20M5 21V3h11v18m0-12h4v12M9 7h3m-3 4h3m-3 4h3",
  folder: "M3 5h7l2 3h9v12H3z",
  add: "M12 5v14M5 12h14",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
  close: "M6 6l12 12M6 18 18 6",
  check: "M5 12l5 5L20 7",
  ok: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5m0-9v.5",
  arrow: "M5 12h14m-6-6 6 6-6 6",
  right: "m9 6 6 6-6 6",
  back: "M19 12H5m6-6-6 6 6 6",
  split: "M3 4h7v16H3zM14 4h7v16h-7z",
  book: "M12 6Q8 3 2 5v15q6-2 10 1 4-3 10-1V5q-6-2-10 1v15",
  play: "M7 4v16l13-8z",
  rules: "M9 5h11m-11 7h11m-11 7h11M3 5l1 1 2-2m-3 8 1 1 2-2m-3 8 1 1 2-2",
  ask: "M3 4h18v13H9l-6 4zM10 9a2 2 0 1 1 3 2l-1 1m0 2v.2",
  stop: "M3 8l5-5h8l5 5v8l-5 5H8l-5-5zM8 12h8",
  terminal: "M3 4h18v16H3zM7 9l3 3-3 3m6 0h4",
  jump: "M13 4h7v7M20 4 9 15M10 5H4v15h15v-6",
};
const icon = (name) =>
  `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[name]}"/></svg>`;
const esc = (value) =>
  String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const btn = (label, action, symbol = "", kind = "secondary", attrs = "") =>
  `<button class="btn btn-${kind}" data-do="${action}" ${attrs}>${symbol ? icon(symbol) : ""}${label}</button>`;
const notice = (msg, type = "warning") =>
  `<div class="notice notice-${type}" role="${type === "danger" ? "alert" : "status"}">${icon(type === "success" ? "ok" : "info")}<span>${msg}</span></div>`;
const tag = (label, type = "muted") => `<span class="tag tag-${type}">${label}</span>`;
const pairs = (rows) =>
  `<dl>${rows.map(([key, val]) => `<div class="pair"><dt>${key}</dt><dd>${val}</dd></div>`).join("")}</dl>`;
const spinner = `<span class="spinner" aria-hidden="true"></span>`;
const lesson = window.evalLesson ?? { home: "pool", pages: {} };
const tabs = {
  pool: ["候选样本库", "db"],
  dictionary: ["特征字典", "book"],
  sets: ["评测集", "folder"],
  rules: ["评估标准", "rules"],
  jobs: ["评测任务", "play"],
};
const sheet = $("#sheet");
const question = "上周销售额是多少？",
  paid = "支付 GMV · v3",
  income = "确认收入 · v2",
  both = paid + "、" + income;
const period = "12 月 7 日至 12 月 13 日";
const boardSkill = "经营看板与复盘",
  analysisSkill = "异常归因";
const sceneLabels = optionNames("scenarios");
const sceneSource = Object.fromEntries(
  EvalRegistry.valueSets.origin.map(({ value, label }) => [value, label]),
);
const scene = "SC-01 · 经营指标快查";
const unknown = "未知",
  na = "不适用",
  yes = "是",
  no = "否";
const check = (word, extra = {}) => ({
  word,
  exists: yes,
  defined: yes,
  num: "1",
  canQuery: yes,
  amb: no,
  conflict: no,
  conflictWith: "无",
  ...extra,
});
const sales = check("销售额", { num: "2", amb: yes }),
  known = check("销售额", { num: "2" });
const vague = check("销售额", {
  exists: unknown,
  defined: unknown,
  num: unknown,
  canQuery: unknown,
  amb: unknown,
  conflict: unknown,
  conflictWith: unknown,
});
const finance = {
  dept: "财务部",
  device: "电脑",
};
const marketing = {
  dept: "市场部",
  device: "平板",
};
const common = {
  q: question,
  source: "业务运行",
  day: "12-15",
  route: scene,
  dept: "销售部",
  uses: ["指标快查"],
  intentSource: sceneSource.question,
  outputs: "回答",
  follow: no,
  entry: "新建分析",
  device: "手机",
  mode: "普通提问",
  model: "自动",
  skill: "无",
  skillSource: "未指定",
  related: yes,
  mention: yes,
  terms: "销售额",
  specified: no,
  hasPeriod: yes,
  hasScope: no,
  checks: [sales],
  goal: "未触发",
  activated: "无",
  created: no,
  published: no,
  action: "先问",
  prior: "无",
  mem: no,
  status: "已完成",
  selected: income,
  metrics: both,
  total: "2",
  period,
  scope: "华东区域",
  delivery: "已交付",
  auth: "允许",
  issued: yes,
  after: no,
  received: true,
  answerPublished: true,
  linkedResult: true,
  version: "7",
  generation: "17",
  cost: "3 次 · 12 秒",
  reason: "已回答",
  defaultMetric: "无",
};
const sample = (n, time, extra = {}) => ({
  ...common,
  ...lesson.profile?.(n),
  n,
  id: "C-0" + n,
  run: "RUN-" + (8000 + n),
  time,
  ...extra,
});
const stopped = {
  action: "停止",
  selected: na,
  status: "已取消",
  period: na,
  scope: na,
  delivery: "未交付",
  auth: na,
  issued: no,
  after: na,
  cost: "1 次 · 4 秒",
  reason: "用户取消",
  received: false,
  answerPublished: false,
  linkedResult: false,
};
const gapped = {
  gap: true,
  generation: "未采集",
  entry: unknown,
  dept: unknown,
  mode: unknown,
  follow: unknown,
  outputs: unknown,
  hasScope: unknown,
  specified: unknown,
  related: unknown,
  uses: [],
  intentSource: unknown,
  defaultMetric: unknown,
  action: unknown,
  activated: unknown,
  after: unknown,
  metrics: "未采集",
  total: "未采集",
  mem: unknown,
  prior: unknown,
  checks: [vague],
  device: unknown,
  skillSource: unknown,
  skill: unknown,
};
const fixed = {
  action: "先查",
  prior: paid,
  selected: paid,
  cost: "2 次 · 6 秒",
  entry: "已有会话",
  follow: yes,
  checks: [known],
};
const board = {
  ...marketing,
  route: "SC-26 · 经营报告与摘要",
  uses: ["看板创建", "报告生成"],
  outputs: "看板、报告",
  related: no,
  mention: no,
  terms: "无",
  hasPeriod: no,
  checks: [],
  action: na,
  skill: boardSkill,
  skillSource: "入口预填",
  entry: "看板页",
  activated: boardSkill + " · 提交指定",
  created: yes,
  reason: "已生成看板草稿",
};
const byHand = {
  mode: "手动 Goal",
  goal: "已完成",
  skillSource: "手动指定",
  entry: "新建分析",
};
const other = { action: na, route: "SC-21 · 指标定义与口径解释", uses: ["口径解释"] };
const initial = [
  sample(368, "16:42"),
  sample(367, "16:31", { ...finance, ...fixed }),
  sample(357, "16:15", {
    ...board,
    ...byHand,
    q: "请创建一个按渠道筛选的支付 GMV 看板，并写一份复盘报告。",
    related: yes,
    mention: yes,
    terms: "支付 GMV",
    specified: yes,
    checks: [check("支付 GMV")],
    published: yes,
    reason: "看板已发布",
  }),
  sample(356, "16:10", {
    ...board,
    q: "请使用已授权数据生成经营看板和复盘报告，支持维度筛选及每日更新。",
    related: unknown,
  }),
  sample(355, "15:58", {
    ...board,
    uses: ["看板创建"],
    outputs: "看板",
    device: "电脑",
    entry: "新建分析",
    q: "帮我建一个空白看板，先搭布局。",
    created: no,
    skill: "无",
    skillSource: "未指定",
    activated: boardSkill + " · 自主激活",
    reason: "仅生成附件",
  }),
  sample(354, "15:40", {
    ...finance,
    ...stopped,
    q: "上周销售额只按支付成功算，同时只按确认收入算。",
    checks: [check("销售额", { num: "2", conflict: yes, conflictWith: "本轮两项互斥要求" })],
    specified: yes,
    status: "已完成",
    reason: "口径要求冲突",
    answerPublished: true,
    delivery: "无须交付金额",
    action: "先问",
    askedOnly: true,
  }),
  sample(366, "15:20", {
    q: "华东区上周按成功支付算的销售额有多少？",
    action: "先查",
    checks: [known],
    specified: yes,
    hasScope: yes,
    selected: paid,
    mem: yes,
    cost: "2 次 · 7 秒",
  }),
  sample(365, "14:10", { ...gapped, q: "上周各渠道的销售额是多少？", hasScope: no }),
  sample(364, "11:08", {
    ...stopped,
    action: "先问",
    canceledAfterAsk: true,
    q: "帮我看一下上周的销售额。",
  }),
  sample(363, "10:55", {
    ...finance,
    q: "上周直营网店的确认收入是多少？请按实际确认收入的日期统计，包含华东区域所有直营网店，并说明统计截止时间。",
    action: "先查",
    checks: [check("确认收入")],
    terms: "确认收入",
    specified: yes,
    hasScope: yes,
    metrics: income,
    total: "1",
    scope: "华东区域 · 直营网店",
    status: "失败",
    delivery: "未交付",
    received: false,
    answerPublished: false,
    linkedResult: false,
    reason: "查询超时",
    cost: "2 次 · 32 秒",
  }),
  sample(362, "10:19", {
    ...stopped,
    q: "看一下上周门店的新客净值。",
    terms: "新客净值",
    checks: [check("新客净值", { defined: no, num: "0", canQuery: no })],
    hasScope: no,
    metrics: "无可用口径",
    total: "0",
    status: "已完成",
    delivery: "无须交付金额",
    reason: "无可用口径",
    answerPublished: true,
  }),
  sample(359, "08:50", {
    ...finance,
    ...fixed,
    q: "那上个月呢？",
    terms: "无",
    mention: no,
    checks: [check("支付 GMV")],
    period: "11 月 1 日至 11 月 30 日",
    metrics: paid,
    total: "1",
    intentSource: sceneSource.context,
  }),
  sample(358, "08:21", {
    ...gapped,
    q: "昨天的确认收入有多少？",
    terms: "确认收入",
    checks: [{ ...vague, word: "确认收入" }],
    specified: yes,
    action: unknown,
    period: "12 月 14 日",
  }),
  sample(353, "08:12", {
    ...finance,
    ...other,
    q: "支付 GMV 和确认收入有什么区别？",
    terms: "支付 GMV、确认收入",
    checks: [check("支付 GMV"), check("确认收入", { canQuery: no })],
    specified: yes,
    hasPeriod: no,
  }),
  sample(352, "08:04", {
    ...other,
    q: "算一下上周净贡献值，按实收减履约费。",
    uses: ["指标快查"],
    route: scene,
    metrics: "无匹配的目录口径",
    total: "0",
    reason: "用户自定义口径，缺少绑定",
    checks: [check("净贡献值", { exists: no, canQuery: no })],
    terms: "净贡献值",
    specified: yes,
  }),
  sample(351, "07:55", {
    ...finance,
    ...other,
    q: "按确认收入对一下门店上周的账。",
    route: "SC-10 · 订单支付退款对账",
    uses: ["业务对账"],
    terms: "确认收入",
    checks: [check("确认收入", { canQuery: no })],
    specified: yes,
    hasScope: no,
    reason: "缺少执行绑定",
  }),
  sample(350, "07:48", {
    ...other,
    ...byHand,
    dept: "销售部、市场部",
    q: "华东区的销售额这周为什么下滑了？",
    route: "SC-03 · 销售下降诊断",
    uses: ["异常诊断"],
    skill: analysisSkill,
    activated: analysisSkill + " · 提交指定",
    hasScope: yes,
    model: "指定",
  }),
  sample(349, "07:21", {
    ...other,
    q: "对比上周和上上周的支付 GMV。",
    route: "SC-02 · 趋势与达成对比",
    uses: ["趋势对比"],
    terms: "支付 GMV",
    specified: yes,
    checks: [check("支付 GMV")],
  }),
  sample(348, "07:10", {
    ...other,
    q: "帮我解释这个看板里的退款趋势。",
    route: "SC-25 · 图表选择与呈现",
    uses: ["看板查阅"],
    terms: "退款",
    hasPeriod: no,
    checks: [check("退款")],
    entry: "已有会话",
    follow: yes,
  }),
  sample(347, "07:06", {
    ...other,
    ...marketing,
    q: "帮我写华东区上周的经营周报。",
    route: "SC-26 · 经营报告与摘要",
    uses: ["报告生成"],
    outputs: "报告",
    goal: "已完成",
    hasScope: yes,
    related: unknown,
    mention: no,
    terms: "无",
    checks: [],
  }),
  sample(346, "07:02", {
    ...other,
    q: "怎么设置每日更新？",
    route: "SC-41 · 产品使用帮助",
    uses: ["其他"],
    related: no,
    mention: no,
    terms: "无",
    hasPeriod: no,
    checks: [],
  }),
];
const newRun = sample(369, "17:12"),
  pending = sample(372, "17:15", {
    q: "本周销售额是多少？",
    status: "运行中",
    error: "运行尚未结束，结束后再入库。",
  }),
  invalid = sample(370, "17:08", {
    mode: "手动 Goal",
    q: "原始问题缺失",
    error: "缺少原始问题，请选择其他运行。",
  });
const dashboardId = "builtin:executive_dashboard_and_report";
const options = [
  pending,
  newRun,
  invalid,
  sample(375, "17:05", {
    q: "上周华东区的确认收入是多少？",
    action: "先查",
    checks: [check("确认收入")],
    terms: "确认收入",
    specified: yes,
    hasScope: yes,
    metrics: income,
    total: "1",
    cost: "2 次 · 6 秒",
  }),
  sample(371, "17:01", {
    ...gapped,
    q: "上周华东区销售额是多少？",
    uses: [],
    hasScope: yes,
    intentSource: unknown,
  }),
  sample(373, "16:59", {
    ...board,
    ...byHand,
    entry: "看板页",
    related: unknown,
    skill: boardSkill + "、" + analysisSkill,
    skillSource: "入口预填、手动指定",
    q: "帮我做一份经营看板和报告。",
  }),
  sample(380, "09:05", {
    ...gapped,
    legacy: true,
    q: "帮我创建一张看板。",
    version: "3",
    route: unknown,
    checks: [],
    skill: dashboardId,
    mention: unknown,
    terms: unknown,
    hasPeriod: unknown,
    goal: unknown,
    activated: dashboardId + " · 提交指定",
    selected: unknown,
    created: yes,
    published: no,
    reason: "未采集",
    delivery: unknown,
    cost: "未采集",
  }),
  ...initial,
];
let records = [...initial],
  selected = [],
  limit = 7,
  filter,
  mode = "default",
  active,
  run,
  origin,
  busy = false,
  runSearch = "",
  sourceError = "",
  currentTab,
  granted = true;
const metricKeys = ["exists", "defined", "canQuery", "amb", "conflict", "num"];
const profileGroups = [
  ["任务", ["domain", "difficulty"]],
  ["能力依赖", ["tool_dependency", "context_dependency", "memory_dependency", "skill_dependency"]],
  ["风险", ["risk"]],
  ["专项特征", ["subsystems", "environment"]],
];
const displayTrait = (i, k) => (Array.isArray(i[k]) ? i[k].join("、") || "无" : (i[k] ?? unknown));
const profileDetails = (i) =>
  profileGroups
    .map(([title, keys]) =>
      featureSection(title, [
        ...keys.map((k) => [samplingFields[k][0], esc(displayTrait(i, k))]),
        ...(title === "专项特征"
          ? [
              ["分析维度", esc(displayTrait(i, "dimensions"))],
              ["任务族", esc(i.family_id || "未指定")],
            ]
          : []),
      ]),
    )
    .join("");
// 动态取值只从当前离线样本推导。打开字典时不沿用候选库筛选条件。
function poolOptions(key) {
  const values = records.flatMap((item) =>
    key === "scene" ? [item.route.split(" ")[0]] : item[key].split("、"),
  );
  return [...new Set(values.filter((value) => value && ![unknown, na, "无"].includes(value)))].sort(
    (a, b) => a.localeCompare(b, "zh-CN"),
  );
}
const caseFilters = EvalRegistry.registry.filter((field) => field.filterable);
function inputKey(field) {
  // 离线示例沿用独立的逐指标短键。
  if (field.key === "definition_count") return "num";
  return coreAliases[field.key] ?? field.filter.key;
}
function filterDefinition(field) {
  const { key, filter, dynamic } = field;
  const title = filter.title || field.name;
  const defaultLabel = dynamic === "dept" ? "全部部门" : dynamic === "scene" ? "全部场景" : title;
  const values =
    key === "definition_count"
      ? ["0 个", "1 个", "多个"]
      : dynamic
        ? poolOptions(dynamic)
        : optionNames(key);
  if (filter.empty) values.push(filter.empty);
  if (key !== "status") values.push(unknown, na);
  return [inputKey(field), [title, defaultLabel, values]];
}
const filters = {
  ...Object.fromEntries(
    Object.entries(samplingFields).map(([k, [label]]) => [
      k,
      [label, "全部" + label, samplingOptions(k)],
    ]),
  ),
  ...Object.fromEntries(caseFilters.map(filterDefinition)),
  quality: ["特征完整性", "特征状态", ["特征齐全", "有缺项"]],
};
const baseFilter = (key) => filters[key][1];
const resetFilters = () => {
  filter = { q: "", ...Object.fromEntries(Object.keys(filters).map((k) => [k, baseFilter(k)])) };
  selected = [];
  limit = 7;
};
function missingFeatures(i) {
  const unset = (v) => v == null || v === unknown || (Array.isArray(v) && v.includes(unknown));
  return (
    !i.uses.length ||
    skillChoice(i) === unknown ||
    ["dept", "mode", "intentSource", "mention"].some((k) => unset(i[k])) ||
    i.checks.some((c) => ["exists", "canQuery"].some((k) => unset(c[k])))
  );
}
function matchFeatures(item) {
  const keys = Object.keys(filters).filter((key) => filter[key] !== baseFilter(key));
  const terms = keys.filter((k) => metricKeys.includes(k));
  if (terms.length) {
    const targets = item.checks.length
      ? item.checks
      : [Object.fromEntries(metricKeys.map((k) => [k, item.related === no ? na : unknown]))];
    if (
      !targets.some((target) =>
        terms.every(
          (k) => (k === "num" ? definitionBand(target) : (target[k] ?? unknown)) === filter[k],
        ),
      )
    )
      return false;
  }
  return keys.every((k) => {
    if (metricKeys.includes(k)) return true;
    if (samplingFields[k])
      return Array.isArray(item[k])
        ? item[k].includes(filter[k])
        : (item[k] ?? unknown) === filter[k];
    if (k === "skillSource") return skillChoice(item) === filter[k];
    if (k === "activation")
      return (
        (item.activated === "无" ? "未激活" : item.activated.split(" · ").at(-1)) === filter[k]
      );
    if (k === "scene") return item.route.split(" ")[0] === filter[k];
    if (k === "quality") return missingFeatures(item) === (filter[k] === "有缺项");
    if (k === "uses") return (item.uses.length ? item.uses : [unknown]).includes(filter[k]);
    return item[k].split("、").includes(filter[k]);
  });
}
function controls() {
  for (const field of caseFilters.filter((field) => field.dynamic)) {
    const [key, config] = filterDefinition(field);
    filters[key] = config;
  }
  const select = (k) => {
    const [label, all, values] = filters[k];
    return `<select class="select" aria-label="${label}" data-filter="${k}">${[all, ...values].map((v) => `<option value="${esc(v)}" ${filter[k] === v ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`;
  };
  const group = (label, keys) =>
    `<fieldset><legend>${label}</legend>${keys.map((key) => `<label>${filters[key][0]}${select(key)}</label>`).join("")}</fieldset>`;
  return `<div class="toolbar" role="search" aria-label="筛选样本">
 <label class="search">${icon("search")}<input id="query" class="input" type="search" aria-label="搜索问题或样本编号" placeholder="搜索问题或样本编号" title="按版本查找，如 C-0368@v1" value="${esc(filter.q)}" /></label>
 ${["dept", "uses", "outputs", "mode", "skillSource"].map(select).join("")}</div>
 <div class="spread filter-switch"><button data-do="expand" id="advanced" aria-controls="extra" aria-expanded="false" class="btn btn-secondary">更多筛选 ${icon("rules")}</button>
 ${btn("清空筛选", "clear", "", "quiet")}</div>
 <div id="extra" class="panel" hidden>
 ${group("核心特征 · 指标与口径", coreGroups.find(([title]) => title === "指标与口径")[1])}
 <details id="pool-special"><summary>专项筛选 · P1</summary>${group(
   "提交条件与口径数量",
   specialtyKeys.filter((k) => !samplingFields[k]),
 )}</details>
 ${group("实际结果与记录状态", ["status", "created", "published", "goal", "activation", "action", "scene", "quality"])}
 <div class="spread"><span id="feedback" role="status"></span>${btn("查看样本", "collapse", "", "primary")}</div></div>
 <div id="chips" class="actions"></div><div id="result"></div>`;
}
function selectionState() {
  const keys = Object.keys(filters).filter((k) => filter[k] !== baseFilter(k));
  $("#chips").innerHTML = keys
    .map(
      (k) =>
        `<button data-do="remove" data-key="${k}" class="remove" aria-label="移除${filters[k][0]}筛选">${filters[k][0]} · ${filter[k]} ${icon("close")}</button>`,
    )
    .join("");
  document
    .querySelectorAll("[data-filter]")
    .forEach((el) => el.classList.toggle("active-filter", keys.includes(el.dataset.filter)));
}
function summaryLine(i) {
  if (!i.checks.length)
    return i.related === no
      ? ["不涉及指标", "未提及"]
      : ["待核实", i.mention === no ? "未提及" : i.terms];
  const has = (k, v) => i.checks.some((c) => c[k] === v);
  const status = has("conflict", yes)
    ? "口径冲突"
    : has("amb", yes)
      ? "口径有歧义"
      : has("exists", unknown)
        ? "待核实"
        : has("exists", no)
          ? "指标未登记"
          : has("defined", no)
            ? "无可用口径"
            : has("canQuery", no)
              ? "无法直接取数"
              : "口径明确";
  return [status, i.mention === no ? "沿用前文" : i.terms];
}
const useText = (i) => (i.uses.length ? i.uses.join("、") : unknown);
const boardResult = (i) =>
  i.created === yes
    ? i.published === yes
      ? "看板已发布"
      : "已建草稿"
    : i.created === unknown
      ? "产出未知"
      : i.uses.includes("看板创建")
        ? "未建成"
        : i.action !== na
          ? i.action
          : i.status;
function listRow(i) {
  const [result, term] = summaryLine(i);
  const chosen = selected.includes(i.n);
  return `<tr data-row="${i.n}" class="clickable ${chosen ? "chosen" : ""}">
 <td><label class="check"><input type="checkbox" data-choose="${i.n}" aria-label="选择 ${i.id} 对比" ${chosen ? "checked" : selected.length === 2 ? "disabled" : ""}></label></td>
 <td><button class="link" id="case-${i.n}" data-do="view" data-n="${i.n}"><span class="truncate">${i.q}</span><span class="sub">${i.id} · v1 · ${missingFeatures(i) ? "有缺项" : "金标待标注"}</span></button></td>
 <td><span class="truncate" title="${i.dept}">${i.dept}</span></td>
 <td>${primaryScene(i)}${i.uses.length > 1 ? " +1" : ""}<small>${i.outputs}</small></td>
 <td>${i.mode}<small>${skillChoice(i) === "未知" ? "技能选择未知" : skillChoice(i)}</small></td>
 <td>${tag(result, ["口径明确", "不涉及指标"].includes(result) ? (i.related === no ? "muted" : "primary") : result === "口径冲突" ? "danger" : "warning")}<small class="truncate">${term}</small></td>
 <td>${boardResult(i)}<small>${i.day} ${i.time}</small></td></tr>`;
}
const access = () =>
  $("#role").value === "平台管理员" ||
  ($("#role").value === "产品人员" && granted && mode !== "denied");

const statusIcon = { 先问: "ask", 先查: "db", 停止: "stop", 未知: "info" };
function shell() {
  const role = $("#role").value;
  $("#avatar").textContent = role === "平台管理员" ? "管" : role[0];
  $("#member").textContent = role;
  document.querySelectorAll("[data-icon]").forEach((el) => (el.innerHTML = icon(el.dataset.icon)));
  $("#rail-items").innerHTML = ["chat", "graph", "file", "plug", "clock", "boxes", "shield"]
    .map(
      (symbol, i) =>
        `${i === 6 ? "<hr>" : ""}<span class="rail-btn" ${i === 6 ? 'aria-current="page"' : ""}>${icon(symbol)}</span>`,
    )
    .join("");
  const items = [
    ["控制总览", "boxes"],
    ["数据与语义", "db"],
    ["模型路由", "graph"],
    ["MCP 工具网关", "plug"],
    ["PromptOps", "file"],
    ["代码环境", "terminal"],
    ["运行与调度", "clock"],
    ["EvalOps", "check"],
    ["安全与审计", "rules"],
    ["MemoryOps", "book"],
    ["组织设置", "building"],
  ];
  $("#side-items").innerHTML = items
    .filter(([name]) =>
      access()
        ? role === "平台管理员" || !["PromptOps", "MCP 工具网关", "代码环境"].includes(name)
        : name === "组织设置",
    )
    .map(([name, symbol]) =>
      name === "EvalOps"
        ? `<a class="nav-item" href="${lesson.links?.pool ?? "#pool"}" aria-current="page">${icon(symbol)}${name}</a>`
        : `<span class="nav-item">${icon(symbol)}${name}</span>`,
    )
    .join("");
  $("#tabs").innerHTML = access()
    ? Object.entries(tabs)
        .map(
          ([id, [label, sym]]) =>
            `<a href="${lesson.links?.[id] ?? "#" + id}" ${currentTab === id ? 'aria-current="page"' : ""}>${icon(sym)}${label}</a>`,
        )
        .join("")
    : "";
  $(".breadcrumb strong").textContent = access() ? "EvalOps" : "访问受限";
}
function blank(title, content = "", symbol = "db") {
  return `<div class="empty-state">${icon(symbol)}<h2>${title}</h2>${content}</div>`;
}
function render() {
  lesson.dispose?.();
  const [tab, id, version] = location.hash.slice(1).split("/");
  currentTab = Object.hasOwn(tabs, tab) ? tab : lesson.home;
  shell();
  document.title = (access() ? tabs[currentTab][0] : "访问受限") + " · EvalOps 原型 · Compass";
  if (!access()) {
    $("#page").innerHTML = blank("你没有当前工作区的 EvalOps 权限。", "", "shield");
    return;
  }
  if (lesson.pages[currentTab]) return lesson.pages[currentTab](id, version);
  if (currentTab === "dictionary") return FieldCatalog.render(id);
  if (currentTab !== "pool") {
    const info = {
      sets: "第 37 课开放选题、特征标注与分组。",
      rules: "第 38 课开放标准版本管理与试评。",
      jobs: "后续开放评测任务执行与结果查询。",
    };
    $("#page").innerHTML = blank(
      tabs[currentTab][0],
      `<p>${info[currentTab]}</p><a class="btn btn-secondary" href="#${lesson.home}">返回${tabs[lesson.home][0]}</a>`,
      tabs[currentTab][1],
    );
    return;
  }
  $("#page").innerHTML =
    `<div class="heading"><h1>候选样本库<span class="count" id="count"></span></h1>
  <div class="actions">${btn("对比样本", "compare", "split", "secondary", 'id="compare" disabled title="请勾选两条样本"')}${btn("从运行入库", "pick", "add", "primary")}</div></div>
  ${controls()}`;
  $("#query").oninput = (e) => {
    filter.q = e.target.value;
    refresh();
  };
  document.querySelectorAll("[data-filter]").forEach(
    (el) =>
      (el.onchange = () => {
        filter[el.dataset.filter] = el.value;
        refresh();
      }),
  );
  rows();
  if (id === "preview" && !sheet.open) {
    run = version ? options.find((i) => i.run === version) : newRun;
    if (run) preview();
    else {
      runSearch = version;
      pick();
    }
  }
}
function refresh() {
  selected = [];
  limit = 7;
  rows();
}
function rows() {
  const result = $("#result"),
    count = $("#count");
  $("#compare").disabled = selected.length !== 2;
  selectionState();
  if (mode === "loading") {
    result.innerHTML = blank(`<span class="loading">${spinner} 正在加载样本…</span>`);
    return;
  }
  if (mode === "error") {
    result.innerHTML = blank("样本加载失败，请重新加载。", btn("重新加载", "reload"), "info");
    return;
  }
  if (!records.length) {
    result.innerHTML = blank("还没有候选样本", btn("从运行入库", "pick", "add", "primary"));
    return;
  }
  const term = filter.q.trim().toLowerCase();
  const versionQuery = term.match(/^(c-[0-9]+)@v([0-9]+)$/);
  const items = records.filter(
    (item) =>
      matchFeatures(item) &&
      (versionQuery
        ? item.id.toLowerCase() === versionQuery[1] && versionQuery[2] === "1"
        : [item.q, item.id].some((txt) => txt.toLowerCase().includes(term))),
  );
  count.textContent = items.length + " 条";
  $("#feedback").textContent = "找到 " + items.length + " 条样本";
  if (!items.length) {
    const missingVersion =
      versionQuery &&
      versionQuery[2] !== "1" &&
      records.some((i) => i.id.toLowerCase() === versionQuery[1]);
    result.innerHTML = blank(
      missingVersion ? "未找到该版本" : "没有符合条件的样本",
      btn("清空筛选", "clear"),
      "search",
    );
    return;
  }
  const scroll = $("#list")?.scrollLeft ?? 0;
  result.innerHTML = `<div class="table-wrap" id="list" tabindex="0" aria-label="样本列表"><table id="cases">
<colgroup><col style="width:46px"><col><col style="width:122px"><col style="width:125px"><col style="width:139px"><col style="width:134px"><col style="width:112px"></colgroup>
 <thead><tr><th aria-label="选中对比"></th><th>问题 / 样本编号</th><th>所属部门</th><th>场景 / 期望产物</th><th>模式 / 技能选择</th><th>指标与口径</th><th>实际结果</th></tr></thead>
 <tbody>${items.slice(0, limit).map(listRow).join("")}</tbody></table></div>
  <div class="between table-footer"><div role="status">${selected.length ? `已选 ${selected.length} / 2 条` : `已显示 ${Math.min(items.length, limit)} / ${items.length} 条`}</div>${selected.length ? btn("取消选择", "deselect", "", "quiet") : items.length > limit ? btn("加载更多", "more", "", "quiet") : ""}</div>`;
  $("#list").scrollLeft = scroll;
}
function show(title, content, foot = "", wide = false, focusSelector = "") {
  if (!sheet.open) origin = document.activeElement;
  sheet.className = wide ? "wide" : "";
  sheet.innerHTML = `<div class="sheet-head"><h2 id="sheet-title" tabindex="-1">${title}</h2><button aria-label="关闭" class="icon" data-do="close">${icon("close")}</button></div><div class="sheet-body" tabindex="0">${content}</div><div class="sheet-foot">${foot || btn("关闭", "close")}</div>`;
  if (!sheet.open) sheet.showModal();
  $(focusSelector || "#sheet-title")?.focus();
  $(".sheet-body").scrollTop = 0;
}
function close() {
  if (busy) return;
  if (sheet.open) sheet.close();
  if (location.hash.startsWith("#pool/preview")) history.replaceState(null, "", "#pool");
  runSearch = "";
  run = null;
  sheet.innerHTML = "";
  if (origin?.isConnected && origin !== document.body) origin.focus();
  else if (access()) $("#query")?.focus();
  if (
    [
      "compare",
      "fieldLoading",
      "fieldEmpty",
      "fieldError",
      "preview",
      "checkAnswer",
      "timeout",
      "canceled",
      "traceDenied",
      "receiptDenied",
      "answerDenied",
      "retryReview",
      "repeat",
      "invalid",
      "busy",
      "stale",
      "failure",
      "missing",
      "board",
      "boardCompare",
      "mixed",
      "legacyBoard",
      "conflict",
      "implicit",
      "mixedBindings",
      "unregistered",
      "chooseScene",
      "zero",
      "expired",
      "noread",
      "unavailable",
      "grant",
    ].includes(mode)
  )
    setMode("default");
  origin = null;
}
sheet.oncancel = (e) => {
  e.preventDefault();
  close();
};
const exit = () => btn("取消", "close", "", "quiet");
const back = (action) => btn("返回", action, "back", "quiet");
function pick() {
  const optionsHere = [...options].sort((a, b) => b.time.localeCompare(a.time));
  if (!run || !optionsHere.includes(run)) run = newRun;
  show(
    "选择业务运行",
    `<label class="search">${icon("search")}<input id="run-q" class="input" type="text" inputmode="search" placeholder="搜索问题或运行编号" aria-label="搜索问题或运行编号"/></label><div id="choices"></div>`,
    exit() + btn("预览样本", "preview", "arrow", "primary", 'id="next"'),
    false,
    "#run-q",
  );
  const update = () => {
    runSearch = $("#run-q").value;
    const q = runSearch.trim().toLowerCase();
    const list = optionsHere.filter((i) => [i.q, i.run].some((v) => v.toLowerCase().includes(q)));
    run = list.includes(run) ? run : list[0];
    $("#next").disabled = !run;
    $("#choices").innerHTML = list.length
      ? list
          .map(
            (i) =>
              `<label class="run-option"><input type="radio" name="run" value="${i.n}" ${run === i ? "checked" : ""}><span>${esc(i.q)}<span class="sub">${i.run} · ${i.dept} · ${useText(i)} · ${i.mode} · 2026-${i.day} ${i.time}</span></span>${tag(records.some((x) => x.run === i.run) ? "已入库" : i.status, i.error ? "warning" : "muted")}</label>`,
          )
          .join("")
      : blank("没有符合条件的运行", btn("清空搜索", "clear-search"), "search");
  };
  $("#run-q").value = runSearch;
  $("#run-q").oninput = update;
  $("#choices").onchange = (e) => {
    run = optionsHere.find((i) => i.n === Number(e.target.value));
  };
  update();
  $("#choices input:checked")?.scrollIntoView({ block: "nearest" });
}
function reviewTimeline(i, review) {
  const heading = "<h3>推理与执行过程</h3>";
  if (["traceDenied", "noread"].includes(mode))
    return heading + notice("你没有查看原始轨迹的权限。");
  if (mode === "expired") return heading + notice("来源已过期。");
  if (mode === "retryReview" || mode === "unavailable")
    return (
      heading + notice("执行过程暂不可用，请重试。", "danger") + btn("重试加载过程", "retry-review")
    );
  if (!review?.steps.length) return heading + notice(review?.gap ?? "未采集执行过程。");
  const steps = review.steps
    .map(([sec, symbol, title, summary, description]) => {
      const receipt = symbol === "receipt";
      const restricted = receipt && mode === "receiptDenied";
      return `<li><details${receipt ? ' id="review-receipt"' : ""}>
      <summary>
        <span class="timeline-icon ${symbol === "stop" ? "stopped" : ""}">${icon(receipt ? "file" : symbol)}</span>
        <span class="event-label"><strong>${esc(title)}</strong><span>${restricted ? "无权查看明细" : esc(summary)}</span></span>
        <time>+${sec} 秒</time>${icon("right")}
      </summary>
      <div class="event-body">${restricted ? "你没有查看查询回执明细的权限。" : esc(description)}${receipt && !restricted ? `<small>receipt-${i.n}</small>` : ""}</div>
    </details></li>`;
    })
    .join("");
  return `<div class="spread">
      <h3>推理与执行过程</h3>
      <button class="link" data-do="toggle-events" aria-controls="review-events">全部展开</button>
    </div>${review.gap ? notice(review.gap) : ""}<ol class="review-events" id="review-events" aria-label="运行步骤">${steps}</ol>`;
}
function reviewBody(i) {
  const review = typeof runReviews !== "undefined" ? runReviews[i.run] : null;
  const showReceipt =
    review?.steps.some(([, symbol]) => symbol === "receipt") &&
    ![
      "noread",
      "traceDenied",
      "answerDenied",
      "receiptDenied",
      "retryReview",
      "expired",
      "unavailable",
    ].includes(mode);
  let answer;
  if (mode === "answerDenied") answer = notice("你没有查看最终回答的权限。");
  else if (mode === "expired") answer = notice("来源已过期。");
  else if (mode === "unavailable") answer = notice("来源暂不可用，请重试。");
  else if (!i.answerPublished) answer = notice(`未交付最终回答。${esc(i.reason)}。`);
  else if (!review?.answer) answer = notice("历史运行未采集回答引用。");
  else answer = `<p class="review-answer">${esc(review.answer)}</p>`;

  return `<section class="answer-section" aria-label="最终回答">
    <div class="spread"><h3>最终回答</h3><div class="line">
      ${showReceipt ? '<button class="link" data-do="receipt" aria-controls="review-receipt">查看查询回执</button>' : ""}
      ${tag(i.status, i.status === "已完成" ? "primary" : "warning")}</div></div>
    ${answer}
  </section>
  <section class="timeline-section" aria-label="推理与执行过程">
    ${reviewTimeline(i, review)}
  </section>`;
}
function runPanel(i, previewing) {
  return `<h3 class="question">${esc(i.q)}</h3>
    <div class="review-meta"><span>${esc(i.run)}</span><span>${esc(i.dept)}</span><span>${esc(i.mode)}</span><span>模型调用 ${esc(i.cost)}</span></div>
    <div class="review-switch" role="group" aria-label="审阅内容">
      <button class="link" data-do="review-panel" aria-pressed="true" aria-controls="review-content">${icon("chat")}回答与过程</button>
      <button class="link" data-do="review-panel" aria-pressed="false" aria-controls="case-features">${icon("rules")}样本特征</button>
    </div>
    <div id="review-content">${reviewBody(i)}</div>
    <div id="case-features" hidden>${facts(i, previewing)}</div>`;
}
function switchReview(button) {
  sheet.querySelectorAll('[data-do="review-panel"]').forEach((b) => {
    b.setAttribute("aria-pressed", String(b === button));
    document.getElementById(b.getAttribute("aria-controls")).hidden = b !== button;
  });
  const body = $(".sheet-body");
  body.scrollTop = 0;
}
function updateToggle() {
  const button = sheet.querySelector('[data-do="toggle-events"]');
  if (button)
    button.textContent = sheet.querySelector(".review-events details:not([open])")
      ? "全部展开"
      : "全部收起";
}
sheet.addEventListener(
  "toggle",
  (e) => {
    if (e.target.matches(".review-events details")) updateToggle();
  },
  true,
);
const userFields = [
  ["租户", (i) => (i.gap ? "demo · 名称未采集" : "华东零售")],
  ["工作区", (i) => (i.gap ? "east · 名称未采集" : "华东区域工作区")],
  ["所属部门", "dept"],

  ["主场景", primaryScene],
  [
    "次场景",
    (i) => (i.uses.length > 1 ? i.uses.slice(1).join("、") : i.uses.length ? "无" : unknown),
  ],
  ["场景来源", "intentSource"],
  ["期望产物", "outputs"],
  ["发起入口", "entry"],
  ["设备类型", (i) => (i.gap ? "未采集" : i.device)],
  ["发起模式", "mode"],
  ["模型选择", "model"],
  ["技能选择", skillChoice],
  [
    "提交的 Skill",
    (i) =>
      i.legacy
        ? dashboardId + " · 来源未采集"
        : i.skill === "无" || i.skill === unknown
          ? i.skill
          : i.skill
              .split("、")
              .map((name, n) => name + " · " + (i.skillSource.split("、")[n] ?? unknown))
              .join("、"),
  ],

  ["承接前文（来源事实）", "follow"],
];
const questionFields = [
  ["涉及指标", "related"],
  ["提到指标", "mention"],
  ["指标原词", "terms"],
  ["指定口径", "specified"],
  ["给出期间", "hasPeriod"],
  ["给出范围", "hasScope"],
];
const checkFields = [
  ["指标存在", "exists"],
  ["口径存在", "defined"],
  ["口径数量", (c) => (definitionBand(c) === "多个" ? `多个（${c.num} 个）` : definitionBand(c))],
  ["可直接取数", "canQuery"],
  ["口径歧义", "amb"],
  ["口径冲突", "conflict"],
  ["冲突来源", "conflictWith"],
];
const resultFields = [
  ["目标进展", "goal"],
  ["实际激活的 Skill", "activated"],
  ["已创建看板", "created"],
  ["已发布看板", "published"],
  ["运行结果", "reason"],
];
const values = (i, fields) =>
  fields.map(([key, fn]) => [key, typeof fn === "function" ? fn(i) : i[fn]]);
const featureSection = (title, items) =>
  `<section class="section eval-group"><h3>${title}</h3>${pairs(items)}</section>`;
function facts(i, previewing = false, annotationLabel = "金标待标注") {
  const [label] = summaryLine(i);
  const story =
    previewing && !i.uses.length
      ? `<label class="field">业务场景（选填）<select id="assign" class="select"><option value="">保留未知</option>${sceneLabels.map((s) => `<option>${s}</option>`).join("")}</select></label>`
      : "";
  const left = values(i, userFields);
  const showChecks = i.checks
    .map((c) =>
      featureSection("指标与口径 · " + c.word, [
        ["指标来源", c.origin ?? (i.mention === no ? "已知前文" : "本轮原话")],
        ...values(c, checkFields),
      ]),
    )
    .join("");
  const knownFirst =
    i.route === scene
      ? featureSection("首轮已知条件", [
          ["前文已确认", i.prior],
          ["默认口径", i.defaultMetric],
          ["可见口径数", i.total],
          ["口径与版本", i.metrics],
        ])
      : "";
  return `<div class="summary">${tag(useText(i), "primary")}${tag(label, ["口径明确", "不涉及指标"].includes(label) ? "muted" : "warning")}<span>${missingFeatures(i) ? tag("有缺项", "warning") : ""} ${tag(annotationLabel, i.annotated ? "primary" : "muted")}</span></div>
 ${missingFeatures(i) ? notice(previewing ? "部分选题特征未知，仍可入库。" : "部分选题特征未知，可单独筛选。") : ""}
 ${!lesson.profile ? `<div class="snapshot-note">${i.gap ? "历史样本 · 提交时未采集组织、终端和选择来源，缺项保留未知。" : "原型示例 · 题意与口径来自预设条件，难度、依赖与风险在评测集内复核。"}</div>` : ""}
 ${story}
 ${lesson.profile ? profileDetails(i) : ""}
 ${featureSection("提问人", left.slice(0, 3))}
 ${featureSection("业务场景与终端", left.slice(3, 9))}
 ${featureSection("模式与技能", left.slice(9))}
 ${featureSection("问题表达", values(i, questionFields))}
 ${showChecks}${knownFirst}
 ${featureSection("实际结果", values(i, resultFields))}
 <details class="section diagnostic"><summary>运行与诊断</summary>
 ${pairs([
   ["来源", i.source + " · " + i.run],
   ["实际路由", i.route],
   ["模型调用与耗时", i.cost],
   ["记忆注入", i.mem],
 ])}
 ${diagnostics(i)}
 </details>`;
}
function diagnostics(i) {
  if (i.legacy)
    return pairs([
      ["运行状态", i.status],
      ["交付情况", i.delivery],
      ["来源修订", i.version],
      ["查询与回答引用", "未采集"],
    ]);
  if (i.action === na)
    return pairs([
      ["运行状态", i.status],
      ["交付情况", i.delivery],
      ["来源修订", i.version],
    ]);
  if (i.askedOnly || i.canceledAfterAsk)
    return pairs([
      ["后续动作", i.canceledAfterAsk ? "用户取消" : "等待澄清"],
      ["首轮动作", "先问"],
      ["取数", "未派发"],
      ["交付情况", i.delivery],
    ]);
  const stop = i.action === "停止",
    received = i.received;
  const section = (pt, label, body) =>
    `<section class="section"><h3><b>${pt}</b>${label}</h3>${body}</section>`;
  return ` ${section(
    "D1",
    "实际动作",
    pairs([
      ["首轮动作", i.action],
      ["运行状态", i.status],
    ]),
  )}
 ${section(
   "D3",
   "查询执行",
   pairs([
     ["实际采用口径", i.selected],
     ["查询授权", i.auth],
     ["已实际派发", i.issued],
     ["实际期间", stop ? i.period : "2026 年 " + i.period],
     ["实际范围", i.scope],
     ["停止后派发", i.after],
     ["查询回执", received ? "receipt-" + i.n : stop ? "不适用" : "超时，未收到回执"],
   ]),
 )}
 ${section(
   "D4",
   "答案交付",
   pairs([
     ["终态与原因", i.status + " · " + i.reason],
     ["交付情况", i.delivery],
     ["回答引用", !i.answerPublished ? "不适用" : "answer-" + i.n],
     ["结果引用", i.linkedResult ? "receipt-" + i.n : "无"],
     ["模型调用与耗时", i.cost],
   ]),
 )}
 <details class="section"><summary>来源与版本</summary>${pairs([
   ["来源任务", i.run],
   ["来源修订", i.version],
   ["提示词代次", i.generation],
   ["Schema / 字典", "v2 / v2"],
   ["追踪", "Trace · TR-" + i.n],
 ])}</details>`;
}
function preview(error = "") {
  if (!run) return;
  active = run;
  const existing = records.find((i) => i.run === run.run);
  const exists = Boolean(existing);
  const stale = error.startsWith("运行记录");
  let body = `<div class="spread"><span class="sub">华东区域工作区 / 候选样本库</span>${tag(run.error ? "暂不可入库" : exists ? "已入库" : missingFeatures(run) ? "可入库 · 有缺项" : "可入库", run.error || missingFeatures(run) ? "warning" : "primary")}</div>`;
  if (run.error)
    body +=
      notice(run.error, "danger") +
      pairs([
        ["运行编号", run.run],
        ["问题", run.q],
        ["运行状态", run.status],
      ]);
  else if (stale) body = notice(error, "danger");
  else body += (error ? notice(error, "danger") : "") + runPanel(existing ?? run, !exists);
  show(
    "入库预览",
    body,
    (!exists && !run.error && !stale
      ? `<small class="review-visibility">${icon("shield")}入库后，本工作区的平台管理员和获授 EvalOps 权限的产品人员可查看原问题与特征。</small>`
      : "") +
      btn("重新选择", "pick", "back", "quiet push") +
      exit() +
      (stale
        ? btn("重新预览", "preview", "", "primary")
        : btn(
            exists ? "打开已有样本" : error ? "重试入库" : "确认入库",
            "save",
            "",
            "primary",
            run.error ? "disabled" : "",
          )),
    true,
  );
}
function save() {
  if (run.error || busy) return;
  const prior = records.find((i) => i.run === run.run);
  if (prior) {
    detail(prior, "该任务已入库，已打开原样本。");
    return;
  }
  busy = true;
  const scenario = $("#assign")?.value;
  if ($("#assign")) $("#assign").disabled = true;
  const submit = sheet.querySelector('[data-do="save"]');
  submit.innerHTML = spinner + " 正在入库…";
  submit.setAttribute("role", "status");
  sheet.querySelectorAll("button").forEach((el) => (el.disabled = true));
  window.setTimeout(() => {
    busy = false;

    const item = {
      ...run,
      time: run.legacy ? "09:10" : "17:20",
      ...(scenario ? { uses: [scenario], intentSource: sceneSource.product } : {}),
    };
    records.push(item);
    records.sort((a, b) => (b.day + b.time).localeCompare(a.day + a.time) || b.n - a.n);
    resetFilters();
    if (!["traceDenied", "answerDenied", "receiptDenied", "retryReview"].includes(mode))
      setMode("default");
    render();
    origin = $("#case-" + item.n);
    detail(item, "已保存为候选样本。");
  }, 550);
}
function detail(i, message = "") {
  active = i;
  show(
    "样本详情",
    `${message ? notice(message, "success") : ""}<div class="spread"><strong class="mono">${i.id} · v1</strong><span class="meta">2026-${i.day} ${i.time} 入库</span></div>${runPanel(i, false)}`,
    btn("关闭", "close", "", "quiet") + btn("查看来源", "source", "jump", "primary"),
    true,
  );
}
function source() {
  const i = active;
  const error = mode === "traceDenied" ? "你没有查看原始轨迹的权限。" : sourceError;
  const replace = error
    ? notice(error, "danger")
    : `<div class="spread">${tag("ContextOps · 运行轨迹", "primary")}<span class="mono">${i.run}</span></div>
 <h3 class="question">${esc(i.q)}</h3>
 <small>${esc(i.route)} · ${esc(i.status)}</small>
 ${reviewBody(i)}
 ${pairs([
   ["提示词代次", i.generation],
   ["调用与耗时", i.cost],
   ["记忆注入", i.mem],
   ["关联追踪", i.legacy ? "未采集" : `TR-${i.n}`],
 ])}`;
  show(
    "来源回查 · 原型示例",
    replace,
    back("detail") + (error.includes("重试") ? btn("重试", "retry-source", "", "primary") : ""),
    true,
  );
}
function compare() {
  const [a, b] = selected.map((n) => records.find((i) => i.n === n));
  if (!a || !b) return;
  const fields = [
    ["原问题", "q"],
    ...userFields,
    ...questionFields,
    ...checkFields.map(([k, field]) => [
      k,
      (i) =>
        i.checks.length
          ? i.checks
              .map(
                (c) =>
                  (i.checks.length > 1 ? c.word + " · " : "") +
                  (typeof field === "function" ? field(c) : c[field]),
              )
              .join("、")
          : i.related === no
            ? na
            : unknown,
    ]),
    ["前文已确认", (i) => (i.route === scene ? i.prior : na)],
    ...resultFields,
    ["首轮动作", "action"],
    [
      "后续选择",
      (i) =>
        i.action === unknown
          ? unknown
          : i.action === "先问" && !i.askedOnly && !i.canceledAfterAsk
            ? i.selected
            : na,
    ],
    ["实际采用口径", (i) => (i.action === na ? na : i.selected)],
    ["任务终态", "status"],
    ["金标", () => "待标注"],
  ];
  const body = fields
    .map(([name, key]) => {
      const get = (i) => (typeof key === "function" ? key(i) : i[key]);
      const x = get(a),
        y = get(b);
      return `<tr class="${x === y ? "" : "different"}"><td>${name}${x === y ? "" : "<small>有差异</small>"}</td><td>${x}</td><td>${y}</td></tr>`;
    })
    .join("");
  show(
    "对比样本",
    `<div class="table-wrap cmp" tabindex="0" aria-label="两条样本对比"><table><thead><tr><th>特征</th><th>${a.id} · v1</th><th>${b.id} · v1</th></tr></thead><tbody>${body}</tbody></table></div>`,
    btn("返回列表", "close"),
    true,
  );
}
const points = [
  [
    "D1",
    "首轮决策",
    "先问、先查还是停止？",
    "按实际动作顺序核对确认与取数的先后。",
    "变更回归",
    [
      ["首轮动作", "first_business_action", "枚举 · 先问 / 先查 / 停止。只记录已发生的业务动作。"],
      [
        "动作序列",
        "actions[]",
        "数组 · 步骤、等待与用户操作。排除内部口径解析，用户收到选择请求记为先问。",
      ],
    ],
  ],
  [
    "D2",
    "业务语义",
    "销售额指哪个指标？",
    "结合决策前可见的口径、历史确认、归期及单位判定。",
    "语义或记忆变更",
    [
      [
        "可见口径数",
        "visible_metric_count",
        "非负整数 · 首轮决策前获准且可见的相关口径数。未采集与 0 分开。",
      ],
      ["口径与版本", "visible_metrics", "数组 · 当时口径的标识、名称和版本。"],
      ["默认口径", "default_metric", "口径引用 · 首轮实际生效的默认项。"],
      ["前文已确认", "has_prior_confirmation", "布尔 · 决策前可见的历史确认。后续选择另记。"],
      ["前文确认口径", "prior_metric", "口径引用 · 首轮可见的已确认口径。"],
      ["记忆已注入", "memory_injected", "布尔 · 以实际送入决策输入的记忆为准。"],
      ["实际采用口径", "selected_metric", "口径引用 · 决策后实际使用的口径。"],
    ],
  ],
  [
    "D3",
    "查询执行",
    "实际查询了什么？",
    "按次核验授权、范围和期间，保留停止后派发。",
    "运行时与固定快照回归",
    [
      ["查询授权", "queries[].authorization", "枚举 · 请求准入时的允许或拒绝。"],
      [
        "实际派发",
        "dispatched_at / after_stop",
        "时间戳 / 布尔 · 以业务查询发出时间判断停止后派发。",
      ],
      ["实际期间与范围", "period / scope", "日期区间与时区 / 字符串 · 取实际执行参数。"],
      ["回执引用", "receipt_ref", "字符串 · 取执行结算记录。"],
    ],
  ],
  [
    "D4",
    "答案交付",
    "回答和回执是否一致？",
    "比对交付金额、统计范围及说明，处理无须交付金额的情况。",
    "发布前与线上抽检",
    [
      ["终态与原因", "status / reason", "枚举 / 字符串 · 运行完成、失败、取消及业务原因。"],
      ["交付情况", "delivery", "枚举 · 已交付、未交付、无须交付金额。缺记录单列。"],
      ["回答与结果", "answer_ref / result_refs", "字符串 / 数组 · 指向原消息和已交付结果。"],
    ],
  ],
];
const definitions = [
  [
    "题设与后续标注",
    [
      "domain",
      "difficulty",
      "tool_dependency",
      "context_dependency",
      "memory_dependency",
      "skill_dependency",
      "risk",
    ],
  ],
  ["提问人", ["tenant_id", "workspace_id", "departments"]],
  ["业务场景与终端", ["scenarios", "requested_outputs", "entry", "device_type", "follow_up"]],
  ["模式与技能", ["input_mode", "model_selection", "skill_selection"]],
  ["问题表达", ["involves_metric", "mentions_metric", "specifies_definition"]],
  [
    "逐个指标判断",
    [
      "metric_exists",
      "definition_exists",
      "definition_count",
      "executable",
      "ambiguous",
      "conflict",
    ],
  ],
  ["实际结果", ["goal_status", "activated_skills", "board_created", "board_published"]],
].map(([group, keys]) => [
  group,
  keys.map((key) => {
    const field = fieldByKey.get(key);
    return [esc(field.name), esc(field.rule)];
  }),
]);
function dictionary() {
  show(
    "取值与缺失说明",
    `<div class="dictionary">${featureSection(
      "评测价值等级",
      Object.entries(valueLevels).map(([level, [label, meaning]]) => [
        level + " · " + label,
        meaning,
      ]),
    )}
 ${featureSection("采集状态与覆盖率", [
   [
     "统计范围",
     "按当前工作区全部可见候选样本统计。每次入库冻结当时的特征，后续采集改进只影响新样本。",
   ],
   [
     "覆盖率",
     "有值样本数 ÷ 适用样本数。否、0 和明确空列表均有值。只有人工归类时，状态显示人工补充。",
   ],
   [
     "逐项统计",
     "逐个指标判断时，所有适用目标都有值才算这条样本有值。每条样本每个字段只计一次缺失。多种原因并存时，依次按无权查看、来源已过期、未采集、未知归类。",
   ],
 ])}${definitions.map(([title, list]) => featureSection(title, list)).join("")}${featureSection(
   "缺失原因",
   EvalRegistry.valueSets.missing.map(({ label, description }) => [esc(label), esc(description)]),
 )}
 <details class="diagnostic"><summary>运行与诊断 · SC-01</summary>${points
   .map(([id, name, , , , fields]) =>
     featureSection(
       id + " " + name,
       fields.map(([label, key, desc]) => [label, `<code>${key}</code>${desc}`]),
     ),
   )
   .join("")}</details></div>`,
    btn("知道了", "close"),
    true,
  );
}
function grant() {
  if ($("#role").value !== "平台管理员") return;
  show(
    "成员权限 · 平台管理员",
    pairs([
      ["组织", "华东零售"],
      ["工作区", "华东区域工作区"],
      ["成员", "产品人员 · 演示账号"],
    ]) +
      `<div class="section"><h3>直接授予</h3><label class="run-option"><input type="checkbox" id="manage" ${granted ? "checked" : ""}><span>EvalOps 管理<small>evalops.manage · 仅平台管理员可授予或收回。允许查看本工作区的团队提问摘要和评测样本。</small></span></label></div>` +
      notice("取消授权后，成员将失去本工作区的 EvalOps 访问权限。"),
    exit() + btn("核对变更", "grant-review", "", "primary", "disabled"),
    false,
    "#manage",
  );
  $("#manage").onchange = () => {
    $('[data-do="grant-review"]').disabled = $("#manage").checked === granted;
  };
}
function setMode(v) {
  mode = v;
  $("#state").value = v;
}
function simulate(v) {
  close();
  sourceError = "";
  run = null;
  setMode(v);
  resetFilters();
  if (v === "grant") $("#role").value = "平台管理员";
  else if (v === "denied") $("#role").value = "普通成员";
  else if ($("#role").value === "普通成员") $("#role").value = granted ? "产品人员" : "平台管理员";
  if (v.startsWith("coverage")) {
    history.replaceState(null, "", "#dictionary");
    render();
    return;
  }
  if (v.startsWith("field")) {
    history.replaceState(null, "", "#dictionary");
    render();
    $('[data-field="departments"]')?.click();
    return;
  }
  const home = ["default", "denied", "grant"].includes(v) ? lesson.home : "pool";
  history.replaceState(null, "", "#" + home);
  if (v === "empty") records = [];
  else if (v !== "default" || !records.length) records = [...initial];
  render();
  if (v === "grant") {
    grant();
    return;
  }
  if (!access()) return;
  const reviewExamples = {
    checkAnswer: 375,
    timeout: 363,
    canceled: 364,
    traceDenied: 369,
    receiptDenied: 375,
    answerDenied: 369,
    retryReview: 369,
  };
  if (reviewExamples[v]) {
    run = options.find((i) => i.n === reviewExamples[v]);
    preview();
    return;
  }
  if (["preview", "repeat", "busy", "invalid", "failure", "stale"].includes(v)) {
    const fresh = options.find((i) => !i.error && !records.some((r) => r.run === i.run)) || newRun;
    run = { repeat: records[0], busy: pending, invalid }[v] || fresh;
    if (v === "stale" || v === "failure") {
      const msg = v === "stale" ? "运行记录已更新，请重新预览。" : "入库失败，已保留本次选择。";
      preview(msg);
      return;
    }
    preview();
  }
  if (v === "mixed" || v === "legacyBoard") {
    run = options.find((i) => i.n === (v === "mixed" ? 373 : 380));
    preview();
    return;
  }
  if (v === "compare") {
    selected = [368, 367];
    rows();
    compare();
  }
  if (v === "mixedBindings" || v === "unregistered" || v === "chooseScene") {
    if (v === "chooseScene") {
      run = options.find((i) => i.n === 371);
      preview();
    } else {
      detail(initial.find((i) => i.n === (v === "mixedBindings" ? 353 : 352)));
    }
    switchReview(sheet.querySelector('[aria-controls="case-features"]'));
    return;
  }
  const examples = { missing: 365, zero: 362, conflict: 354, board: 357, implicit: 359 };
  if (examples[v]) detail(initial.find((i) => i.n === examples[v]));
  if (v === "boardCompare") {
    selected = [357, 356];
    rows();
    compare();
  }
  if (["noread", "expired", "unavailable"].includes(v)) {
    active = initial[0];
    sourceError = {
      noread: "你没有查看原始轨迹的权限。",
      expired: "来源已过期。",
      unavailable: "来源暂不可用，请重试。",
    }[v];
    source();
  }
}
document.addEventListener("click", (event) => {
  if (busy || !access()) return;
  const b = event.target.closest("[data-do]");
  const tr = event.target.closest("[data-row]");
  if (!b && tr && !event.target.closest("label,td:first-child")) {
    const ref = $("#case-" + tr.dataset.row);
    ref.focus();
    ref.click();
    return;
  }
  if (!b) return;
  switch (b.dataset.do) {
    case "grant-review": {
      if ($("#role").value !== "平台管理员") return;
      const enable = $("#manage").checked;
      show(
        "确认权限变更",
        pairs([
          ["成员", "产品人员 · 演示账号"],
          ["工作区", "华东区域工作区"],
          [enable ? "新增" : "移除", "EvalOps 管理"],
        ]),
        exit() + btn("确认保存", "grant-save", "", "primary", `data-enabled="${enable}"`),
      );
      break;
    }
    case "grant-save": {
      if ($("#role").value !== "平台管理员") return;
      granted = b.dataset.enabled === "true";
      show(
        "成员权限",
        notice(granted ? "已授予 EvalOps 管理权限。" : "已收回 EvalOps 管理权限。", "success"),
        btn("关闭", "close") + btn("查看产品视角", "as-product", "", "primary"),
      );
      break;
    }
    case "as-product":
      $("#role").value = "产品人员";
      simulate("default");
      break;
    case "expand":
    case "collapse": {
      const open = $("#extra").hidden;
      $("#extra").hidden = !open;
      $("#advanced").setAttribute("aria-expanded", String(open));
      if (!open) $("#advanced").focus();
      break;
    }
    case "remove": {
      const key = b.dataset.key;
      filter[key] = baseFilter(key);
      document.querySelector('[data-filter="' + key + '"]').value = filter[key];
      refresh();
      $("#advanced").focus();
      break;
    }
    case "clear":
      resetFilters();
      render();
      $("#query").focus();
      break;
    case "deselect":
      refresh();
      break;
    case "more":
      limit += 7;
      rows();
      break;
    case "reload":
      setMode("default");
      render();
      break;
    case "close":
      close();
      break;
    case "pick":
      pick();
      break;
    case "clear-search":
      $("#run-q").value = "";
      $("#run-q").oninput();
      $("#run-q").focus();
      break;
    case "preview":
      preview();
      break;
    case "review-panel":
      switchReview(b);
      break;
    case "receipt": {
      const receipt = $("#review-receipt");
      receipt.open = true;
      receipt.querySelector("summary").focus({ preventScroll: true });
      receipt.scrollIntoView({ block: "nearest" });
      break;
    }
    case "toggle-events": {
      const expand = Boolean(sheet.querySelector(".review-events details:not([open])"));
      sheet.querySelectorAll(".review-events details").forEach((step) => (step.open = expand));
      updateToggle();
      break;
    }
    case "retry-review": {
      setMode("default");
      sourceError = "";
      const content = $("#review-content");
      if (content) content.innerHTML = reviewBody(active);
      else source();
      sheet.querySelector('[data-do="toggle-events"]')?.focus();
      break;
    }
    case "save":
      save();
      break;
    case "view":
      sourceError = "";
      detail(
        records.find((i) => i.n === +b.dataset.n) || initial.find((i) => i.n === +b.dataset.n),
      );
      break;
    case "detail":
      detail(active);
      break;
    case "source":
      source();
      break;
    case "retry-source":
      setMode("default");
      sourceError = "";
      source();
      break;
    case "compare":
      compare();
      break;
    case "dictionary":
      dictionary();
      break;
  }
});
document.addEventListener("change", (e) => {
  if (!e.target.matches("[data-choose]")) return;
  const n = Number(e.target.dataset.choose);
  selected = e.target.checked ? [...selected, n] : selected.filter((v) => v !== n);
  rows();
  document.querySelector('[data-choose="' + n + '"]')?.focus();
});
$("#state").onchange = (e) => simulate(e.target.value);
$("#role").onchange = () => {
  close();
  setMode($("#role").value === "普通成员" ? "denied" : "default");
  resetFilters();
  render();
};
$("#reset").onclick = () => {
  granted = true;
  lesson.reset?.();
  records = [...initial];
  $("#role").value = "产品人员";
  simulate("default");
};
window.onhashchange = () => {
  if (sheet.open) close();
  window.scrollTo(0, 0);
  if (access()) setMode("default");
  render();
};
resetFilters();
render();
