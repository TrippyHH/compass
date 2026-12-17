import { written, generated } from "./case-model.mjs";
import { overview, compactOverview } from "./factory.mjs";

// 本课细节图以 1040 宽的坐标系绘制。图中文字在离线构建时同时进入检索索引。
const ink = "#172f28",
  green = "#235946",
  teal = "#0f695a",
  muted = "#50665b",
  blue = "#2e5972",
  sand = "#835321";
const line = "#cbdad0",
  soft = "#e8f3eb",
  mist = "#ecf3f8",
  cream = "#fcf2dc",
  paper = "#f7f9f6",
  white = "#fff";
const rect = (x, y, w, h, fill = white, stroke = line, r = 10, dash = "") =>
  `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}" stroke="${stroke}" stroke-width="1.2" stroke-dasharray="${dash || "none"}"/>`;
const t = (x, y, s, size = 16, color = ink, weight = 450, anchor = "start") =>
  `<text x="${x}" y="${y}" font-size="${size}" font-weight="${weight}" fill="${color}" text-anchor="${anchor}">${s}</text>`;
const mid = (x, y, s, ...rest) => t(x, y, s, ...rest, "middle");
const path = (d, color = line, arrow = false, dash = "") =>
  `<path d="${d}" fill="none" stroke="${color}" stroke-width="${arrow ? 1.8 : 1.4}" stroke-linejoin="round" stroke-dasharray="${dash || "none"}" ${arrow ? 'marker-end="url(#end)"' : ""}/>`;
const connect = (x, y, a, b = y, dashed = false) =>
  path(`M${x} ${y} L${a} ${b}`, green, true, dashed ? "6 5" : "");
const box = (x, y, w, title, sub, fill = white, stroke = line, color = ink) =>
  [
    rect(x, y, w, 76, fill, stroke),
    mid(x + w / 2, y + 30, title, 18, color, 640),
    mid(x + w / 2, y + 55, sub, 14, fill === green ? white : muted, 450),
  ].join("");
function graph(title, h, shapes) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1040 ${h}" role="img" aria-label="${title}">
<defs><marker id="end" markerWidth="8" markerHeight="8" refX="7.3" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8 L2 4Z" fill="${green}"/></marker></defs>
<g font-family="-apple-system,BlinkMacSystemFont,PingFang SC,Microsoft YaHei,sans-serif">${shapes.flat(Infinity).join("\n")}</g>
</svg>`;
  return { title, svg };
}

const systems = graph("第 36 课架构 · 提问时记录，选题时读取", 434, [
  [2, 348, 695].map((x, i) => [
    rect(x, 2, 343, 429, [paper, soft, mist][i], "none", 12),
    t(
      x + 20,
      33,
      ["浏览器", "Web  ·  身份与候选资产", "Agent  ·  运行与归并"][i],
      18,
      [muted, green, blue][i],
      650,
    ),
  ]),
  [0, 1].map((i) => [
    t(22, 75 + i * 137, ["01　用户提问", "02　产品选题"][i], 14, muted, 590),
    box(
      22,
      89 + i * 137,
      239,
      ["分析输入框", "EvalOps 工作台"][i],
      ["原话、模式、逐项技能来源", "预览、确认、筛选与回查"][i],
    ),
    connect(262, 127 + i * 137, 388),
    mid(324, 114 + i * 137, ["发起任务", "登录会话"][i], 14, green, 500),
  ]),
  box(390, 89, 242, "受理与鉴权", "补齐范围、部门与设备"),
  box(390, 226, 242, "候选样本服务", "权限复核、校验与去重", green, green, white),
  connect(633, 127, 778),
  mid(705, 113, "提交头", 14, green, 550),
  connect(633, 254, 778),
  mid(705, 242, "受信 HTTP", 14, green, 550),
  connect(779, 280, 635, 280, true),
  mid(705, 302, "摘要与修订", 14, green, 550),
  box(781, 89, 238, "业务运行", "语义匹配、动作、查询、交付"),
  box(781, 226, 238, "任务摘要服务", "任务归并、场景与指标判断", white, "#9eb5c5", blue),
  rect(22, 353, 239, 58, white, line),
  mid(141, 377, "Web 代码 · 只读字典", 16, green, 600),
  mid(141, 398, "类型、枚举与操作能力", 14, muted, 450),
  path("M262 381H322V317H422V304", green, true),
  mid(290, 369, "规则", 14, green, 540),
  rect(390, 353, 242, 58, white, "#9ebaa7"),
  mid(511, 377, "web/main", 17, green, 650),
  mid(511, 398, "授权、Case v2 与审计", 14, muted, 450),
  connect(511, 303, 511, 351),
  t(528, 333, "确认入库", 14, green, 520),
  rect(781, 353, 238, 58, white, "#9eb5c5"),
  mid(900, 377, "agent/main", 17, blue, 650),
  mid(900, 398, "快照、加密帧、尝试与回执", 14, muted, 450),
  path("M974 166V195H1029V332H976V351", green, true),
  t(989, 188, "写入", 14, blue, 550),
  connect(900, 352, 900, 305),
  t(915, 333, "只读", 14, blue, 550),
]);

function timeline(title, actors, events, h) {
  const xs = [124, 390, 652, 917];
  const lines = actors.flatMap(([name, sub], i) => [
    rect(xs[i] - 118, 2, 236, 64, i === 1 ? green : soft, i === 1 ? green : line),
    mid(xs[i], 28, name, 17, i === 1 ? white : ink, 640),
    mid(xs[i], 50, sub, 14, i === 1 ? white : muted, 450),
    path(`M${xs[i]} 66V${h - 10}`, "#b6c8bf", false, "5 5"),
  ]);
  return graph(title, h, [
    lines,
    events.map(([y, from, to, msg, kind]) => {
      if (from === "band")
        return [
          rect(6, y, 1028, 35, kind ? cream : mist, "none", 6),
          t(21, y + 23, msg, 15, kind ? sand : blue, 620),
        ];
      const left = xs[from],
        right = xs[to];
      const color = kind === "error" ? sand : green;
      if (left === right)
        return [
          path(`M${left} ${y - 14}h30v24h-28`, color, true),
          t(left + 43, y + 4, msg, 15, ink, 500),
        ];
      return [
        connect(left, y, right, y, kind === "return"),
        mid((left + right) / 2, y - 9, msg, 15, color, 540).replace(
          "<text ",
          '<text paint-order="stroke" stroke="#fff" stroke-width="5" stroke-linejoin="round" ',
        ),
      ];
    }),
  ]);
}
const capture = timeline(
  "业务时序 · 从提交到结算的五个采集时点",
  [
    ["用户", "提问与确认"],
    ["Web", "受理与授权目录"],
    ["Agent", "推理、动作与工具"],
    ["运行记录", "agent/main"],
  ],
  [
    [102, 0, 1, "原话、模式、技能选择"],
    [141, 1, 2, "请求 + 提交快照"],
    [180, 2, 3, "E1　根 Run 与提交快照"],
    [219, 2, 1, "以提问人的权限匹配目录"],
    [258, 1, 2, "目标词、候选 ID 与可执行性", "return"],
    [297, 2, 3, "E2　决策输入与授权匹配"],
    [
      313,
      "band",
      0,
      "首轮截止点　保留第一次业务动作之前能看到的内容。图中第一个动作是向用户澄清口径。",
    ],
    [386, 2, 0, "E3　向用户发出澄清问题 · ask"],
    [425, 0, 2, "用户选择口径 · choose"],
    [464, 2, 3, "E3　等待与选择记录"],
    [503, 2, 3, "E4　逐次记录授权、派发与回执"],
    [542, 2, 3, "E5　运行终态与消息引用"],
    [581, 2, 0, "回答与可见结果", "return"],
    [598, "band", 0, "此时还没有创建 Case。只有产品人员选取这次任务，才进入 E6。", true],
  ],
  645,
);

const confirm = timeline(
  "E6 入库时序 · 两次读取，一次短事务",
  [
    ["产品人员", "选题与确认"],
    ["Web", "候选样本服务"],
    ["Agent", "读取任务快照"],
    ["Web 数据库", "web/main"],
  ],
  [
    [106, 0, 1, "①　选择根 Run，打开预览"],
    [147, 1, 2, "复核工作区 · review=true"],
    [188, 2, 1, "来源、修订与获准明细", "return"],
    [229, 1, 0, "显示原文、回答与过程", "return"],
    [250, "band", 0, "预览可以取消。确认时只回传根运行、来源修订和可选的场景补充。"],
    [322, 0, 1, "②　POST cases"],
    [363, 1, 2, "重读原任务 · review=false"],
    [404, 2, 1, "返回当前摘要与修订", "return"],
    [444, 1, 0, "若修订变化，409 重新预览", "error"],
    [463, "band", 0, "仅当修订一致且任务可入库，才进入 Web 本地事务。", true],
    [535, 1, 3, "③　锁定并复核权限版本，按任务插入或复用 Case"],
    [576, 1, 3, "同一事务写审计，失败则整体回滚"],
    [617, 3, 1, "提交成功 · 返回固定版本", "return"],
    [658, 1, 0, "200　新建或复用", "return"],
  ],
  675,
);

const mapping = graph("从首轮授权目录到 Case v2 · 双指标专项测试", 379, [
  rect(2, 2, 1036, 55, green, green),
  t(21, 36, "问题级　·　原文同时提到两个指标", 17, white, 620),
  t(1014, 36, "features.mentions_metric = true", 17, white, 550, "end"),
  [
    [2, 256, "01　对齐原话与别名"],
    [298, 344, "02　核对每个目标的候选"],
    [682, 356, "03　写入 metric_checks[]"],
  ].map(([x, w, name]) => [rect(x, 77, w, 237, paper), t(x + 16, 108, name, 16, ink, 640)]),
  [0, 1].map((i) => {
    const y = 124 + 92 * i;
    return [
      box(
        16,
        y,
        228,
        i ? "客单价" : "支付 GMV",
        i ? "原词匹配　→　客单价" : "别名匹配　→　支付gmv",
      ),
      connect(245, y + 38, 312),
      box(
        314,
        y,
        312,
        i ? "b　客单价" : "a　支付金额",
        i ? "已登记 · 无可用执行条件" : "已登记 · 有绑定且允许查询",
        white,
        line,
        ink,
      ),
      connect(627, y + 38, 696),
      rect(698, y, 325, 76, i ? cream : soft, "none"),
      t(715, y + 29, "metric_exists", 16, ink, 520),
      t(999, y + 29, "true", 16, green, 680, "end"),
      t(715, y + 56, "executable", 16, ink, 520),
      t(999, y + 56, i ? "false" : "true", 16, i ? sand : green, 680, "end"),
    ];
  }),
  t(18, 353, "边界", 16, sand, 650),
  t(
    82,
    353,
    "完整检查后明确查无，两个值均为 false。目录无权读取或匹配被截断时，相应判断保留 null。",
    16,
    ink,
    450,
  ),
]);

const entity = (x, y, w, title, rows, header = green) => [
  rect(x, y, w, 58 + rows.length * 32, white, line, 9),
  rect(x, y, w, 44, header, header, 8),
  t(x + 16, y + 28, title, 17, white, 620),
  rows.map(([badge, name, kind], i) => [
    t(x + 15, y + 71 + 32 * i, badge, 13, header, 650),
    t(x + 58, y + 71 + 32 * i, name, 15, ink, 510),
    t(x + w - 14, y + 71 + 32 * i, kind, 13, muted, 450, "end"),
  ]),
];
const caseSection = (y, title, detail, columns, color, shade) => [
  rect(350, y, 683, 34, shade, "none", 4),
  t(364, y + 23, title, 16, color, 660),
  t(778, y + 23, detail, 15, color, 600),
  columns.map(([name, type, meaning, source], i) => {
    const row = y + 34 + i * 30;
    return [
      rect(350, row, 683, 30, i % 2 ? paper : white, "none", 0),
      t(364, row + 20, name, 15, ink, 570),
      t(558, row + 20, type, 14, muted, 450),
      t(665, row + 20, meaning, 15, ink, 490),
      t(778, row + 20, source, 15, color, 480),
    ];
  }),
];
const er = graph("Web ER 图 · 复合外键与 evalops_case 全部 23 列", 923, [
  rect(2, 2, 324, 858, paper),
  t(17, 31, "web/main · 工作区与成员授权", 17, green, 650),
  entity(
    17,
    55,
    253,
    "web.workspace",
    [
      ["PK", "id", "uuid"],
      ["", "tenant_id", "uuid"],
    ],
    blue,
  ),
  entity(17, 245, 253, "web.workspace_member", [
    ["PK", "id", "uuid"],
    ["FK", "tenant_id", "uuid"],
    ["FK", "workspace_id", "uuid"],
    ["FK", "tenant_member_id", "uuid"],
    ["", "role_key", "text"],
    ["", "permission_keys", "text[]"],
  ]),
  entity(
    17,
    563,
    253,
    "web.tenant_member",
    [
      ["PK", "id", "uuid"],
      ["", "tenant_id", "uuid"],
    ],
    blue,
  ),
  path("M55 177V245", green),
  t(70, 206, "1 : 0..*　工作区授权", 15, green, 600),
  t(70, 228, "tenant_id + workspace_id", 14, muted),
  path("M55 495V563", green),
  t(70, 523, "0..* : 1　成员授权", 15, green, 600),
  t(70, 545, "tenant_id + tenant_member_id", 14, muted),
  path("M270 135H348", green),
  mid(309, 124, "1 : 0..*", 14, green, 650),
  rect(17, 695, 253, 61, soft, "none"),
  t(31, 719, "工作区成员权限", 16, green, 650),
  t(31, 743, "permission_keys 含 evalops.manage", 13, ink),
  rect(17, 768, 253, 86, cream, "none"),
  t(31, 790, "同一来源任务只入库一次", 16, sand, 660),
  t(31, 816, "UNIQUE (tenant_id, workspace_id,", 14, ink, 520),
  t(31, 840, "source_kind, task_id)", 14, ink, 520),
  rect(348, 2, 687, 858, white, line, 9),
  rect(348, 2, 687, 51, green, green, 8),
  t(364, 34, "web.evalops_case", 19, white, 650),
  t(558, 34, "类型", 16, white, 560),
  t(665, 34, "含义", 16, white, 560),
  t(778, 34, "写入 8 列  +  自动生成 15 列", 16, white, 600),
  caseSection(53, "01　直接写入 · 8 列均为非空", "键、约束与用途", written, green, soft),
  caseSection(
    327,
    "02　P0 单值特征 · 11 个 STORED 生成列",
    "来源路径 · 相对 payload",
    generated.slice(0, 11),
    blue,
    mist,
  ),
  caseSection(
    691,
    "03　运行事实 · 4 个 STORED 生成列",
    "来源路径 · 相对 payload",
    generated.slice(11),
    sand,
    cream,
  ),
  path("M348 252H301V864H175V877", blue, true, "6 5"),
  rect(2, 878, 1033, 43, mist, "#bdcfdc"),
  t(17, 905, "agent/main · agent_run.id", 16, blue, 640),
  t(350, 905, "task_id 逻辑引用根运行。跨库读取由 Agent 经 HTTP 复核当前权限。", 15, ink),
]);

const agent = graph("Agent 运行记录 ER 图 · 取样使用的主要关联", 535, [
  t(13, 25, "agent/main　·　实线为 1 对 0..多，虚线按业务编号回查。只画取样路径。", 15, blue, 580),
  entity(8, 52, 276, "agent_session", [["PK", "id", "会话"]], blue),
  entity(
    377,
    52,
    289,
    "agent_run",
    [
      ["PK", "id", "运行"],
      ["FK", "session_id", "会话"],
      ["", "config_snapshot", "受理信息"],
    ],
    green,
  ),
  entity(
    750,
    52,
    280,
    "agent_command",
    [
      ["PK", "id", "请求"],
      ["FK", "session_id", ""],
      ["FK", "run_id", ""],
    ],
    blue,
  ),
  entity(
    8,
    221,
    276,
    "agent_goal",
    [
      ["PK", "id", "目标"],
      ["FK", "session_id", "会话"],
    ],
    blue,
  ),
  entity(
    377,
    248,
    289,
    "agent_step",
    [
      ["PK", "id", "步骤"],
      ["FK", "run_id", ""],
      ["", "prepared_context", "首轮输入"],
    ],
    green,
  ),
  entity(
    750,
    248,
    280,
    "agent_message",
    [
      ["PK", "id", "消息"],
      ["FK", "run_id", ""],
      ["", "step_id", "关联步骤"],
    ],
    blue,
  ),
  path("M284 103H377 M666 103H750 M144 142V221 M521 206V248 M666 167H705V292H750", green),
  mid(330, 93, "运行", 14, green, 570),
  mid(708, 93, "命令", 14, green, 570),
  path("M430 402V421H177V441 M598 402V442", green),
  rect(8, 442, 315, 85, soft, line),
  t(23, 470, "agent_wait  ·  等待与选择", 16, green, 650),
  t(23, 504, "FK　(run_id, step_id)", 15, ink, 500),
  rect(365, 442, 306, 85, soft, line),
  t(383, 470, "agent_attempt  ·  尝试与回执", 16, green, 650),
  t(383, 504, "FK　(run_id, step_id)", 15, ink, 500),
  path("M705 292V482H739", green, true, "6 5"),
  rect(741, 442, 290, 85, mist, line),
  t(756, 470, "context_decision_summary", 15, blue, 600),
  t(756, 504, "dashboard_asset", 15, blue, 600),
  t(11, 382, "只归并同一目标的连续续轮", 15, muted, 500),
]);

const query = graph("候选查询 · 三种计数范围", 236, [
  box(3, 4, 270, "可用样本 · allowed", "按工作区逐批复核来源", soft, line, green),
  connect(274, 42, 385),
  mid(329, 30, "28 项筛选", 14, muted, 520),
  box(387, 4, 270, "命中样本 · matched", "筛选所有可回查样本", soft, line, green),
  connect(658, 42, 766),
  mid(712, 30, "排序分页", 14, muted, 520),
  box(768, 4, 270, "当前页 · selected", "每页 12 条", soft, line, green),
  [138, 522, 903].map((x, i) => [
    connect(x, 81, x, 124),
    rect(x - 135, 126, 270, 106, white, line),
    mid(x, 157, ["可用总数 available", "命中总数 total", "当前页 items"][i], 16, green, 620),
    mid(
      x,
      187,
      ["部门、技能、路由选项", "17 个维度的整批分布", "按主键取冻结快照"][i],
      15,
      ink,
      500,
    ),
    mid(
      x,
      211,
      ["字典覆盖率独立查询", "每个分组内按题去重", "created_at DESC, case_id"][i],
      14,
      muted,
      450,
    ),
  ]),
]);

export const figures = { overview, systems, capture, mapping, confirm, er, agent, query };

// 小屏按阅读顺序展示，放大与下载始终使用完整矢量图。
export const compact = {
  overview: compactOverview,
  systems: [
    ["提问 · 浏览器 → Web → Agent", "输入框提交原话与选择，Web 补充身份和组织范围。"],
    ["运行 · agent/main", "记录决策输入、业务动作、查询与交付。"],
    ["预览 · Web ↔ Agent", "按授权通过 HTTP 读取任务摘要、明细和来源修订。"],
    ["确认 · web/main", "用特征字典校验，去重后保存样本并写审计。"],
  ],
  capture: [
    ["E1 · Web 受理 → Agent", "原请求绑定根 Run，保留提交快照。"],
    ["E2 · Agent ↔ Web 目录", "保存授权匹配与决策实际可见的输入。"],
    ["E3 · Agent ↔ 用户", "先提问澄清，再记录用户选择。首轮条件在首次业务动作前截止。"],
    ["E4 · 工具 → 回执", "分别记录授权、实际派发与结算。"],
    ["E5 · Agent → 用户", "保留终态、回答和结果引用。此时尚未创建 Case。"],
  ],
  mapping: [
    ["整句 · mentions_metric = true", "原话同时点名支付 GMV 和客单价。"],
    ["支付 GMV → a · 支付金额", "已登记，有执行条件。metric_exists = true，executable = true。"],
    ["客单价 → b · 客单价", "已登记，执行条件不满足。metric_exists = true，executable = false。"],
  ],
  confirm: [
    ["产品 → Web → Agent", "预览请求带 review=true，返回当前修订和获准明细。"],
    ["产品 → Web", "POST cases 回传来源、根运行、修订及可选场景。"],
    ["Web ↔ Agent", "携带 review=false 重读摘要。修订变化时返回 409。"],
    ["Web → web/main", "短事务复核授权、插入或复用 Case、记录审计。成功返回 200。"],
  ],
  er: [
    ["tenant_member → workspace_member", "在工作区成员的 permission_keys 中授予 evalops.manage。"],
    ["workspace → workspace_member", "同一工作区可授权多个成员。"],
    ["workspace → evalops_case", "一个工作区有多条样本。同一来源任务去重。"],
    ["evalops_case ⇢ agent_run", "task_id 逻辑引用根运行。跨库按 HTTP 复核。"],
    ["Case · 8 列直接写入", written.map(([name]) => name).join("、")],
    [
      "P0 · 11 列由数据库生成",
      generated
        .slice(0, 11)
        .map(([name]) => name)
        .join("、"),
    ],
    [
      "运行事实 · 4 列由数据库生成",
      generated
        .slice(11)
        .map(([name]) => name)
        .join("、"),
    ],
  ],
  agent: [
    ["agent_session → agent_run", "同一会话下可有多次运行，按目标关系归并。"],
    ["agent_run → agent_step / agent_message", "从步骤读决策输入，从消息读交付与回执。"],
    ["agent_step → agent_wait / agent_attempt", "按运行和步骤关联等待、选择及每次尝试。"],
  ],
  query: [
    ["可用 · allowed", "available 为通过来源复核的总数。选项和覆盖率读取这一范围。"],
    ["命中 · matched", "28 项筛选得出 total，17 个维度按整批命中分布。"],
    ["当页 · selected", "按入库时间和样本编号排序，每页 12 条。"],
  ],
};
