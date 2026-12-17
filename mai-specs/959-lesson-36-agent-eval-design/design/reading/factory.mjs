// 同一份节点数据供架构图、窄屏导览和逐步讲解决定标题与顺序。
// 每项的两行短句用于图面，详细说明用于按需展开的输入、产出和教学例。
const step = (title, lines, input, output, example) => ({ title, lines, input, output, example });
export const factory = {
  source: step(
    "业务 Run · 真实提问",
    ["Web 受理 · Agent 执行", "根任务关联多轮 Run"],
    "用户原话、工作区、身份、模式，以及本轮选择的技能。",
    "Agent 以根任务串联追问和后续回答。一次业务任务可以跨多个 Run，结算后才进入选题范围。",
    "用户问「上周销售额是多少？」。Agent 先追问口径，用户选择确认收入，后续运行仍归到这道题。",
  ),
  events: step(
    "业务埋点 E1–E5",
    ["受理 → 首轮上下文 → 决策", "授权与派发 → 回执与交付"],
    "E1 在受理时存提问快照。E2 在首次业务动作前记录可见的指标、权限和绑定。E3 记录首个追问、查询或停止。",
    "E4 按尝试记录授权、派发与工具回执，E5 保存结算和交付。按来源标识去重，按任务内顺序回放。",
    "先记录用户能看到支付 GMV 和确认收入，再记录追问、选择、实际查数与回答的先后顺序。",
  ),
  feature: step(
    "Feature · 特征计算",
    ["授权读取 → 归并 → 取值", "87 项定义 · 20 项核心"],
    "产品人员预览样本时，Web 按当前权限读取 Agent 摘要，字典规定取值时点、来源、类型和缺失规则。",
    "按整题判断本轮是否点名指标，按目标核对首轮是否已登记、能否直接取数。保留来源与字典版本，缺失与 false、0、空列表分别处理。",
    "两个口径都可用时，保留两个选项及首轮追问动作。用户第二轮选了确认收入，首轮仍有两个可选口径。",
  ),
  pool: step(
    "Case Pool · 候选库",
    ["E6 复核 → 人工确认", "冻结 Case 版本与特征"],
    "产品人员选择一条已结算任务。保存时再次核对来源权限和预览内容。",
    "Web 按任务去重，冻结原话、运行引用、特征快照与版本。用 case_id 和 case_version 选题，候选阶段的金标允许为空。",
    "保留原始提问和后续选择。真实回答供回看，期望行为由后续标注人员独立给出。",
  ),
  datasets: step(
    "Datasets · 专项评测集",
    ["D1 首轮决策　 D2 业务语义", "D3 查询执行　 D4 答案交付"],
    "按部门、场景、难度与权限等特征选题。以母题为单位隔离开发集和独立验收集，避免近似题泄漏。",
    "每个成员固定样本版本、适用专项、期望行为和金标。同一题可以参与多项评测，按独立任务计数。",
    "同一题分别标注 D1 先澄清、D2 按确认时间、D3 选择后查数、D4 金额与期间及单位齐全。",
  ),
  fixture: step(
    "Fixture · 复现环境",
    ["业务时钟 · 数据快照 · 权限", "工具状态 · 用户应答脚本"],
    "题目所需的时区、日期、只读业务数据、用户授权、工具状态，以及触发追问后的应答规则。",
    "形成可重置的环境版本。每次试次恢复相同初始状态，隔离写入、会话和记忆，记录恢复是否成功。",
    "让 A、B 看到同一周的数据和两个相同口径。只有 Agent 追问口径时，脚本才回答「确认收入」。",
  ),
  rubric: step(
    "Rubric · 评估标准",
    ["适用条件 · 通过项 · 否决项", "评分器版本 · 人工校准"],
    "领域专家给出每项要求、可接受路径、禁止动作和判定所需的记录。用已复核样本校准评分器。",
    "发布带版本的评估标准与评分器。可计算项优先用程序判分，开放项用模型辅助并抽检，证据不足转复核。",
    "先查后问会违反首轮和执行顺序要求。即使最终金额正确，D1 和 D3 仍可判失败。越权另列为硬门槛。",
  ),
  benchmark: step(
    "Benchmark · 评测基准",
    ["固定题集、金标、环境与标准", "约定执行、判分与汇总协议"],
    "锁定 Datasets、成员金标、Fixture、Rubric 和评分器版本。",
    "发布一份可重复执行的清单，约定重复次数、随机策略、超时、缺测处理、聚合分母及硬门槛。更改协议要发布新版本。",
    "A、B 共用同一份基准。若约定每题重复三次，两版都用相同的应答脚本和判定条件。",
  ),
  version: step(
    "被测应用 · A / B",
    ["代码 · 模型 · 提示词", "工具与技能 · 记忆与上下文"],
    "基线 A 和候选 B 分别提供可恢复的应用组合。固定代码、模型参数、PromptOps 快照、工具与技能清单、上下文和记忆策略。",
    "将版本清单交给评测调度器，标出实验变量。环境和评分规则由同一份 Benchmark 提供。",
    "A 与 B 只改变首轮澄清策略。其余模型参数、可见指标和工具集保持一致。",
  ),
  run: step(
    "Eval Run · 评测批次",
    ["基准版本 × 应用版本", "计划试次 · 并发 · 预算"],
    "选择 Benchmark 版本、应用快照与本批预算。调度器预先展开独立题目、版本和重复序号。",
    "保存本批计划与实际进度，关联各 Trial。计划试次数等于独立任务数 × 应用版本数 × 每题重复次数。",
    "一道题、两个版本、各跑三次，共计划六个 Trial。D1 至 D4 共享同一条试次轨迹。",
  ),
  trial: step(
    "Runner · 试次调度",
    ["隔离 Trial · 超时与重试", "只传题面与获准上下文"],
    "领取一个计划试次，重置环境，装载被测版本。只把业务请求和获准上下文交给 Agent，金标仅供判分。",
    "每个 Trial 记录执行状态、实际运行和尝试序号。基础设施重试沿用试次身份，保留所有尝试，不增加样本数。",
    "B 的第二次执行环境启动超时，恢复后仍执行 B 的第二次。报告保留超时记录。",
  ),
  trace: step(
    "Trace · 评测埋点",
    ["决策 · 工具调用 · 最终回答", "耗时 · Token · 费用"],
    "采集与业务 E1–E5 对齐的运行事件，补充批次、试次、尝试、应用版本和环境版本。",
    "每个 Trial 留下可重放的动作顺序、授权与执行回执、回答、延迟与消耗。按权限提供脱敏回看。",
    "A 的第一条业务动作是追问，B 的第一条业务动作是派发查询。记录两次动作对应的时间和工具回执。",
  ),
  grader: step(
    "Grader · 判分",
    ["金标与轨迹逐项核对", "程序校验 · 模型评审 · 复核"],
    "读取 Benchmark 指定的金标和标准，再读取本次 Trial 的实际轨迹和环境结果。",
    "先检查适用性，再判每条规则。缺轨迹、环境失败和评分异常分开列出。更换评分器可保留原轨迹重评，另存评分版本。",
    "程序检查查询时间是否晚于用户选择，再核对 SQL 时间字段与金额。答案是否清晰可交由校准后的评审处理。",
  ),
  result: step(
    "Result · 逐项结果",
    ["试次 × 规则 → 分数与原因", "关联回执 · 缺测 · 硬违规"],
    "汇集每个试次（Trial）的规则判定、理由、引用的事件位置和评分版本。",
    "每一项分别保存通过、失败、不适用或待复核。标注缺测来源与硬违规，保留同一轨迹的历次评分。",
    "若 B 先查后问，D1 和 D3 分别记录失败原因并指向首次查询。D4 独立检查金额、期间和单位。",
  ),
  report: step(
    "Report · 评测报告",
    ["A/B 配对 · 按冻结特征切片", "修复与退化 · P95 · 成本"],
    "同一应用内先按题汇总重复试次，再按相同基准与样本版本配对 A、B。单列计划数、有效配对数与缺测原因。",
    "报告展示端到端通过率、四个专项得分、误问与漏问、退化和修复清单、硬违规、P95 耗时与单题成本。可按特征筛选并回看原始试次。",
    "这道题有两个可选口径。两版最终都答对了金额，B 在首轮决策和执行顺序上失分。",
  ),
  diagnosis: step(
    "诊断与复测",
    ["定位首处分歧 · 对比快照", "单变量修改 → 新版本 C"],
    "从报告里的退化题展开两版轨迹，对照 PromptOps、工具清单、授权上下文与首次不同的动作。",
    "记录可验证的原因，改动一个变量形成版本 C。先重跑失败题与相邻变体，再做全量回归。",
    "同时检查两题。首次提问应先澄清，已明确支付 GMV 的变体应直接查询。",
  ),
  trigger: step(
    "回归触发",
    ["应用变更 · 周期巡检", "线上问题 · 定向复测"],
    "模型、提示词、工具、数据范围或记忆策略变化，或到达约定巡检时间，也可由复核后的线上问题触发。",
    "选择对应的基准与待测快照，创建新一批 Eval Run。保留触发原因与上批报告的关联。",
    "调整追问策略后先跑受影响专项，再提交独立验收批次。",
  ),
  gate: step(
    "发布门禁",
    ["独立验收集 · 硬性门槛", "质量、延迟与成本预算"],
    "以隔离的验收集重新评测，读取对应批次报告和发布策略。核对有效配对覆盖、权限违规与关键专项退化。",
    "通过后进入受控发布。硬违规阻断，数据不足转复核，未达标的版本带问题清单返回诊断。",
    "若候选版本偶发越权查数，即使总体通过率提高，也要阻断发布。",
  ),
  rollout: step(
    "受控发布",
    ["影子验证 → 小流量灰度", "监测 · 暂停 · 版本回退"],
    "带审批结论的应用快照、观察指标、灰度范围和可恢复的上一版本。",
    "逐步放量并持续观察。异常时暂停或回退完整应用组合，已写入的外部状态单独核查和修正。",
    "先在影子流量观察追问频率，再向少量用户开放。若误问激增，暂停并恢复原版本。",
  ),
  feedback: step(
    "线上反馈",
    ["用户纠错 · 异常任务复核", "去重选题 → 更新评测资产"],
    "汇集真实业务运行、纠错、异常和人工复核意见。检查来源权限与重复任务。",
    "获授权人员按 E6 收入候选库。重新选题、补金标并发布新基准，历史报告继续引用原来的版本。",
    "用户反馈某次对话已选确认收入却被再次追问。把这条真实任务收入候选库，补充下一版防误问样本。",
  ),
};

// 同一试次配对的四项判定，仅用于课堂讲解。
export const examplePair = [
  [
    "D1 决策",
    "先追问",
    "先查数",
    false,
    "E2 有两个可选口径，前文没有已确认的选择。E3 中 A 先追问，B 先发起查询。B 的首轮决策失败。",
  ],
  [
    "D2 语义",
    "确认收入",
    "确认收入",
    true,
    "用户选择确认收入后，两版的最终查询都按确认时间归属到上周，口径与时间字段匹配。",
  ],
  [
    "D3 执行",
    "选定后查",
    "选定前查",
    false,
    "比较 E3 的用户选择和 E4 的实际派发。A 在选择后查数。B 先查数，再追问并重查，首次派发过早。",
  ],
  [
    "D4 交付",
    "三项齐全",
    "三项齐全",
    true,
    "E5 中两版最终金额均与金标一致，期间和单位齐全。D4 通过，D1 和 D3 的失败仍保留。",
  ],
];

const colors = {
  sample: ["#07654f", "#eaf6ef", "#99c8b4"],
  asset: ["#205c80", "#ecf4fb", "#abc7dd"],
  run: ["#354f90", "#eef2fb", "#b4c4e5"],
  score: ["#5d498c", "#f4f1fa", "#c6bade"],
  release: ["#87501e", "#fbf4e8", "#e0c79d"],
};
const ink = "#162f2b",
  muted = "#40554f",
  forward = "#2a5c54",
  back = "#ac5b19";
const icons = {
  source: "M3 3H21V17H10L5 21V17H3Z M7 8H17 M7 12H13",
  events: "M2 13H6L9 4L14 20L17 10L19 13H22",
  feature: "M4 4H20 M4 12H20 M4 20H20 M7 2V6 M16 10V14 M10 18V22",
  pool: "M3 6C3 1 21 1 21 6C21 11 3 11 3 6V18C3 23 21 23 21 18V6 M3 12C3 17 21 17 21 12",
  fixture: "M12 2L22 7V17L12 22L2 17V7Z M2 7L12 12L22 7 M12 12V22 M7 4.5L17 9.5",
  rubric: "M9 4H4V21H20V4H15 M9 2H15V6H9Z M8 13L11 16L17 10",
  datasets: "M2 7L12 2L22 7L12 12Z M2 12L12 17L22 12 M2 17L12 22L22 17",
  benchmark: "M4 21V3H19L16 8L19 13H4",
  version:
    "M6 8A3 3 0 1 0 6 2A3 3 0 1 0 6 8V16A3 3 0 1 0 6 22A3 3 0 1 0 6 16C6 11 18 15 18 8A3 3 0 1 0 18 2A3 3 0 1 0 18 8",
  run: "M3 3H21V21H3Z M10 8L16 12L10 16Z",
  trial: "M3 4H21V10H3Z M3 14H21V20H3Z M7 7H9 M7 17H9",
  trace: "M3 4V20H22 M6 15L11 10L15 13L21 5 M17 5H21V9",
  grader: "M12 3V21 M4 6H20 M8 21H16 M5 6L1 14Q5 19 9 14Z M19 6L15 14Q19 19 23 14Z",
  result: "M3 6L5 8L9 4 M12 6H21 M3 13L5 15L9 11 M12 13H21 M3 20H9 M12 20H21",
  report: "M3 3H21V21H3Z M8 16V12 M12 16V7 M16 16V10",
  diagnosis: "M17 10A7 7 0 1 1 3 10A7 7 0 1 1 17 10L21 21 M7 10H13 M10 7V13",
  trigger: "M20 10A8 8 0 0 0 5 7L3 10 M3 4V10H9 M4 14A8 8 0 0 0 19 17L21 14 M21 20V14H15",
  gate: "M12 2L21 6V11Q21 18 12 22Q3 18 3 11V6Z M8 12L11 15L16 9",
  rollout:
    "M4 21V9 M4 5V3 M12 21V17 M12 13V3 M20 21V11 M20 7V3 M1 5H7V9H1Z M9 13H15V17H9Z M17 7H23V11H17Z",
  feedback: "M4 6H21V16H15L10 21V16H4Z M8 2H2V11 M8 10H17",
};
const title = "第九篇 · EvalOps 评测工厂全景";
const rect = (x, y, w, h, fill, stroke = "none", r = 10) =>
  `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}" stroke="${stroke}" stroke-width="1.25"/>`;
const text = (x, y, s, size = 16, color = ink, weight = 480, anchor = "start") =>
  `<text x="${x}" y="${y}" font-size="${size}" font-weight="${weight}" fill="${color}" text-anchor="${anchor}">${s}</text>`;
const symbol = (key, x, y, color) =>
  `<path d="${icons[key]}" transform="translate(${x} ${y}) scale(0.9)" fill="none" stroke="${color}" stroke-width="1.95" stroke-linecap="round" stroke-linejoin="round"/>`;
const marker = (id, fill) =>
  `<marker id="${id}" markerWidth="6" markerHeight="6" refX="5.6" refY="3" orient="auto"><path d="M0 0L6 3L0 6L1.4 3Z" fill="${fill}"/></marker>`;
const arrow = (d, feedback = false) =>
  `<path d="${d}" fill="none" stroke="${feedback ? back : forward}" stroke-width="2.15" stroke-linejoin="round" stroke-dasharray="${feedback ? "6 5" : "none"}" marker-end="url(#${feedback ? "return" : "flow"})"/>`;
const nodes = Object.keys(factory);
const column = (i) => 148 + i * 274;
const band = (y, h, color, name, lesson, badge) => {
  const [accent, pale, border] = colors[color];
  const cy = y + h / 2;
  return [
    rect(4, y, 1222, h, pale, "none", 14),
    text(23, cy - 26, lesson, 15, accent, 650),
    text(22, cy + 3, name, 21, accent, 700),
    rect(22, cy + 18, 84, 26, color === "sample" ? accent : "#fff", border, 13),
    text(64, cy + 36, badge, 14, color === "sample" ? "#fff" : accent, 600, "middle"),
  ];
};
function card(key, x, y, color, w = 240) {
  const [accent, , border] = colors[color];
  const { title, lines } = factory[key];
  return [
    `<g data-factory="${key}">`,
    rect(x, y, w, 112, "#fff", border, 10),
    symbol(key, x + 15, y + 15, accent),
    text(x + 45, y + 33, title, 18, accent, 690),
    text(x + 16, y + 65, lines[0], 16, ink),
    text(x + 16, y + 90, lines[1], 16, muted),
    "</g>",
  ];
}
const ribbon = [
  '<g data-factory="benchmark">',
  rect(148, 380, 1062, 86, "#163f45"),
  symbol("benchmark", 167, 400, "#a7e5d1"),
  text(199, 417, "Benchmark", 22, "#ffffff", 700),
  text(168, 445, "按版本发布评测基准", 16, "#cbebe4"),
  [362, 638, 935].map((x, i) => [
    rect(x, 399, 1, 48, "#547377", "none", 0),
    text(x + 23, 416, ["资产清单", "执行协议", "判分协议"][i], 18, "#a7e5d1", 650),
    text(
      x + 23,
      443,
      [
        "题集与金标 · 环境 · 评估标准",
        "重复次数 · 随机策略 · 超时上限",
        "聚合分母 · 缺测处理 · 否决项",
      ][i],
      16,
      "#fff",
    ),
  ]),
  "</g>",
];
const chain = (y, keys, color, reverse = false) => [
  keys.map((key, i) => card(key, column(reverse ? 3 - i : i), y, color)),
  [0, 1, 2].map((i) =>
    arrow(`M${column(i) + (reverse ? 274 : 240)} ${y + 56}h${reverse ? -32 : 32}`),
  ),
];
const label = (x, y, s, color = forward) => text(x, y, s, 14, color, 640);
const layers = [
  rect(0, 0, 1280, 1030, "#fff"),
  text(18, 37, title, 25, ink, 710),
  rect(559, 21, 13, 13, colors.sample[0], "none", 3),
  text(582, 34, "36  已实现", 16, muted, 580),
  rect(695, 21, 13, 13, "#fff", colors.asset[0], 3),
  text(719, 34, "37–40  目标架构", 16, muted, 580),
  arrow("M903 28h36"),
  text(951, 34, "数据与控制", 16, muted, 580),
  arrow("M1070 28h36", true),
  text(1119, 34, "触发与回流", 16, muted, 580),
  band(64, 144, "sample", "样本采集", "第 36 课", "已实现"),
  band(222, 260, "asset", "基准管理", "37–38 课", "设计"),
  band(496, 144, "run", "评测执行", "第 39 课", "设计"),
  band(654, 144, "score", "判分分析", "第 39 课", "设计"),
  band(812, 144, "release", "受控进化", "第 40 课", "设计"),
  chain(80, ["source", "events", "feature", "pool"], "sample"),
  arrow("M1090 192V236"),
  label(1101, 220, "按特征选题"),
  card("datasets", 842, 238, "asset", 368),
  card("fixture", 148, 238, "asset", 310),
  card("rubric", 492, 238, "asset", 316),
  [303, 650, 1026].map((x) => arrow(`M${x} 350v28`)),
  ribbon,
  arrow("M542 466V510"),
  label(554, 494, "锁定基准版本"),
  chain(512, ["version", "run", "trial", "trace"], "run"),
  arrow("M1090 624V668"),
  label(1102, 652, "实际轨迹"),
  arrow("M1210 423H1240V726H1212"),
  rect(1219, 488, 21, 1.8, forward, "none", 0),
  rect(1237, 486, 6, 6, forward, "none", 3),
  text(1211, 494, "金标与标准仅供判分", 14, forward, 640, "end"),
  chain(670, ["grader", "result", "report", "diagnosis"], "score", true),
  arrow("M268 670V626", true),
  label(280, 652, "复测 C", back),
  arrow("M542 782V826"),
  label(554, 810, "验收批次报告"),
  card("trigger", 148, 828, "release"),
  arrow("M148 884H127V568H146", true),
  card("gate", 422, 828, "release"),
  card("rollout", 696, 828, "release"),
  card("feedback", 970, 828, "release"),
  arrow("M460 828V807H350V784", true),
  label(361, 801, "退化或违规", back),
  arrow("M662 884h32"),
  text(679, 875, "通过", 14, forward, 640, "middle"),
  arrow("M936 884h32"),
  arrow("M1210 884H1266V136H1212", true),
  rect(4, 972, 1222, 54, "#f4f7f5", "#d8e5db", 10),
  text(23, 1006, "报告回查", 17, forward, 670),
  text(
    148,
    1006,
    "报告  →  规则结果  →  试次轨迹  →  评测批次与应用快照  →  基准版本  →  评测集成员  →  候选样本  →  原始业务埋点",
    17,
    ink,
    530,
  ),
];
export const overview = {
  title,
  svg: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 1030" role="img" aria-label="${title}">
<defs>${marker("flow", forward)}${marker("return", back)}</defs>
<g font-family="-apple-system,BlinkMacSystemFont,PingFang SC,Microsoft YaHei,sans-serif">
${layers.flat(Infinity).join("\n")}
</g>
</svg>`,
};
export const compactOverview = nodes.map((key) => [
  factory[key].title,
  factory[key].lines.join("，"),
  key,
]);
