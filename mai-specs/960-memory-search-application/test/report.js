"use strict";
const el = (id) => document.getElementById(id);
const data = JSON.parse(el("dataset").textContent);
const { cases, controls, seeds, rows, panels, rank, summary } = data;
const { groups: g, pairs: p } = summary;
const labels = { A: "关闭记忆", B: "仅预加载", C: "完整配置", D: "给齐背景" };
const arms = Object.keys(labels);
const tasks = { ...cases, ...controls };
const clean = (s) =>
  String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const fmt = (x, n = 1) => (x == null ? "—" : (+x).toFixed(n));
const pct = (x, n = 1) => (x == null ? "—" : fmt(100 * x, n) + "%");
const money = (x) => (x == null ? "未知" : "$" + fmt(x, 3));
const frac = (x) => (!x?.n ? "—" : `${x.hit}/${x.n} · ${pct(x.rate)}`);
const signed = (x, n = 1) => (x == null ? "—" : (x > 0 ? "+" : "") + fmt(x, n));
const tone = (x, v) => `<strong class="${x > 0 ? "good" : x < 0 ? "bad" : ""}">${v}</strong>`;
const ids = (arr) => arr?.join("、") || "无";
const put = (id, t) => (el(id).innerHTML = t);
const countPass = (x) => `${x.passed}/${x.n}`;
const list = (headers, items, style = "") =>
  `<div class="table" tabindex="0" role="region" aria-label="${clean(headers.join("，"))}"><table class="${style}"><thead><tr>${headers.map((h) => `<th scope="col">${h}</th>`).join("")}</tr></thead><tbody>${items.map((cols) => `<tr>${cols.map((v) => `<td>${v}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
const hint = (t) => `<p class="note">${t}</p>`;
const more = (t, body) => `<details><summary>${t}</summary>${body}</details>`;
const stat = (a, b, c) =>
  `<article><b>${a}</b><span class="display">${b}</span><small>${c}</small></article>`;
const cards = (...items) => `<div class="kpis">${items.join("")}</div>`;
const pick = (id, title, items) =>
  `<label>${title}<select id="${id}">${Object.entries(items)
    .map(([k, v]) => `<option value="${clean(k)}">${clean(v)}</option>`)
    .join("")}</select></label>`;
const trigger = (c) => (c.trigger == null ? "可选" : c.trigger ? "应查" : "无需查");
const pool = (k) => (k.startsWith("Q") ? "回归" : k.startsWith("H") ? "留出" : "应用变体");
const kinds = {
  pool: "题目来源",
  trigger: "搜索预期",
  ledger: "需查账",
  quantity: "必要记忆",
  topic: "业务主题",
};
function fields(k, c) {
  return {
    pool: pool(k),
    trigger: trigger(c),
    ledger: c.ledger ? "查账" : "不查账",
    quantity: c.oracle.length + " 条",
    topic: c.group,
  };
}
function filters(prefix, bank) {
  return `<div class="filters">${Object.entries(kinds)
    .map(([key, name]) => {
      const vs = [...new Set(Object.entries(bank).map(([k, c]) => fields(k, c)[key]))];
      return pick(prefix + key, name, { "": "全部", ...Object.fromEntries(vs.map((v) => [v, v])) });
    })
    .join("")}<button type="button" data-clear="${prefix}">重置</button></div>`;
}
function matches(prefix, k, c) {
  return Object.entries(fields(k, c)).every(
    ([key, v]) => !el(prefix + key).value || el(prefix + key).value === v,
  );
}
function card(k, c, extra = "", badge = "") {
  const memories = c.oracle.map((key) => seeds[key]?.content ?? key);
  return `<details class="case"><summary><span class="code">${k}</span><span>${clean(c.title)}</span><span class="sub">${badge || trigger(c) + " · " + (c.ledger ? "查账" : "不查账")}</span></summary>
 <div class="tags">${Object.values(fields(k, c))
   .map((v) => `<span class="tag">${clean(v)}</span>`)
   .join("")}</div>
 <b>用户原话</b><p>${clean(c.question)}</p><b>通过条件</b><p>${clean(c.expected)}</p>
 ${memories.length ? more("查看指定背景 · " + memories.length + " 条", memories.map((t) => `<p>${clean(t)}</p>`).join("")) : ""}
 ${extra}</details>`;
}
const select = (prefix, bank) => Object.entries(bank).filter(([k, c]) => matches(prefix, k, c));
const clear = (prefix) => {
  for (const key in kinds) el(prefix + key).value = "";
};
put("bank", filters("b", tasks) + '<div id="caseList"></div>');
function renderBank() {
  const found = select("b", tasks);
  put(
    "caseList",
    `<div class="note" aria-live="polite">共 ${found.length} 道 · ${found.filter(([k]) => cases[k]).length} 道主任务</div>` +
      found.map(([k, c]) => card(k, c)).join(""),
  );
}
el("bank").onchange = renderBank;
el("bank").querySelector("button").onclick = () => {
  clear("b");
  renderBank();
};
renderBank();
put(
  "arms",
  list(
    ["组别", "模型拿到什么", "回答哪个问题"],
    [
      [
        "A　关闭记忆",
        "无预加载，无记忆工具，服务请求拦截计数。",
        "缺少私人约定时，能完成哪些任务？",
      ],
      ["B　仅预加载", "只提供对话开始时符合条件的背景。", "开场带入的偏好和目标够不够用？"],
      ["C　完整配置", "与 B 相同的预加载策略，加上搜索和详情。", "主动查找多解决几道题？"],
      ["D　给齐背景", "按题目直接提供必要约定，不提供业务实绩。", "材料齐全时，模型能否正确判断？"],
    ],
    "prose",
  ),
);
put(
  "rules",
  list(
    ["指标", "怎样计算"],
    [
      ["工具可用率", "首个合格工作步同时声明搜索和详情的题数 ÷ 有工作步的题数。直接回答另列。"],
      [
        "触发召回与精确率",
        "应查题中实际查过的占比为召回率。所有明确应查或无需查且实际查过的题中，应查题占比为精确率。可选题单列。F1 取两者的调和平均。",
      ],
      [
        "前 K 条找齐率",
        "检索前 K 条覆盖全部指定的现行条目才算找齐。涉及旧版本时，通过详情核验替换关系。",
      ],
      [
        "检索质量",
        "单条查询分别计算。召回率为命中数除以必要项数，精确率除以固定 K。MRR 取首个命中名次倒数的平均值。nDCG 按排名折扣计分，再除以理想顺序的得分。",
      ],
      [
        "应用与交付",
        "先在隐藏版本和组别的答案中核对内容，再查操作记录。只答对内容但缺少必需操作，交付不通过。没有分母的指标显示横线。",
      ],
      [
        "耗时与成本",
        "先逐题计算执行时长差，再取中位数。P95 为从快到慢排列后第 95 百分位。总费用累加完成与失败任务内全部已计费的生成调用。",
      ],
    ],
    "prose",
  ),
);
const palette = ["#8397ab", "#00796c", "#b36e3a"];
const chartList = [];
function draw(id, opt) {
  if (!window.echarts) {
    el(id).hidden = true;
    return;
  }
  const chart = echarts.init(el(id), null, { renderer: "svg" });
  chartList.push(chart);
  chart.setOption({
    color: palette,
    animation: false,
    textStyle: { fontFamily: "system-ui, sans-serif", color: "#354853" },
    tooltip: { trigger: "axis", confine: true },
    legend: { bottom: 0, itemWidth: 14, itemHeight: 9, itemGap: 16, textStyle: { fontSize: 12 } },
    grid: { left: 2, right: 42, top: 15, bottom: 48, containLabel: true },
    ...opt,
  });
}
function bars(id, labels, series, max, unit = "", digits = 0, stack = false) {
  const horizontal = labels.length > 2 || id === "recallPlot";
  draw(id, {
    xAxis: {
      type: "value",
      max,
      axisLabel: { fontSize: 11, formatter: "{value}" + unit },
      splitLine: { lineStyle: { color: "#edf1f3" } },
    },
    yAxis: {
      type: "category",
      data: labels,
      inverse: true,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { fontSize: 12 },
    },
    series: series.map(([name, values]) => ({
      type: "bar",
      name,
      data: values.map((v) => (v == null ? null : +fmt(v, digits))),
      stack: stack ? "tasks" : undefined,
      barMaxWidth: horizontal ? 17 : 22,
      barGap: "30%",
      itemStyle: { borderRadius: stack ? 0 : [0, 3, 3, 0] },
      label: {
        show: true,
        position: stack ? "inside" : "right",
        fontSize: 11,
        color: stack ? "#fff" : "#33485a",
        formatter: (v) => (v.value === 0 && stack ? "" : v.value + unit),
      },
    })),
  });
}
const categories = ["应查", "无需查", "可选"];
const dist = categories.map((t) => Object.values(cases).filter((c) => trigger(c) === t));
bars(
  "distribution",
  categories,
  [
    ["查账", dist.map((q) => q.filter((c) => c.ledger).length)],
    ["不查账", dist.map((q) => q.filter((c) => !c.ledger).length)],
  ],
  undefined,
  "",
  0,
  true,
);
el("distText").textContent =
  `主任务中，${dist[0].length} 道应查，${dist[1].length} 道无需查，${dist[2].length} 道允许自行决定。明确要求查记录的题，即使预期找不到，也要实际查过。`;
const pair = p["NC-OC"],
  old = g.OC,
  now = g.NC;
const effect = (x) =>
  x.net === 0 ? "完成数持平" : (x.net > 0 ? "多完成 " : "少完成 ") + Math.abs(x.net) + " 道题";
const describe = (x) =>
  `新增完成 ${x.wins} 道，退步 ${x.losses} 道，两版都通过 ${x.both} 道，都未通过 ${x.neither} 道。`;
const title = (a) => (a[0] === "O" ? "旧版" : "新版") + " " + a[1];
const taskNames = (keys) =>
  keys.length ? keys.map((k) => `${k} ${clean(cases[k].title)}`).join("、") : "无";
el("headline").textContent = `完整配置从 ${countPass(old)} 到 ${countPass(now)}，${effect(pair)}`;
put(
  "totals",
  cards(
    stat("旧版 C", fmt(old.score) + " 分", countPass(old) + " 题完整通过"),
    stat("新版 C", fmt(now.score) + " 分", countPass(now) + " 题完整通过"),
    stat("同题净变化", signed(pair.delta) + " 分", `新增 ${pair.wins} 道 · 退步 ${pair.losses} 道`),
  ) +
    `<p class="lead">${describe(pair)}其中，9 道留出题${effect(pair.slices.H)}。</p>
 <p><strong>少完成的两题发生了什么？</strong> 一题结束时未确认清理完成，另一题在工作流执行中断。两版均正常结束的 19 题，各通过 16 题。运行异常计入总分。</p>
 <p><strong>单看主动搜索的贡献</strong>，在新版中，C 比 B ${effect(p["NC-NB"])}。这个差值包括了工具声明、主动检索和详情读取带来的共同影响。</p>`,
);
const barsOf = (f) => [
  ["旧版", arms.map((a) => f(g["O" + a]))],
  ["新版", arms.map((a) => f(g["N" + a]))],
];
bars(
  "scores",
  arms.map((a) => a + " " + labels[a]),
  barsOf((z) => z.score),
  100,
  "",
  1,
);
function pairList(items) {
  return list(
    ["比较", "新增", "退步", "均通过", "均未过", "总分差"],
    items.map(([name, x]) => [
      name,
      x.wins,
      x.losses,
      x.both,
      x.neither,
      tone(x.net, signed(x.delta)),
    ]),
  );
}
const outcomeBreakdown = [
  ["需要具体约定", (c) => c.oracle.length > 0],
  ["必须核查空记录", (c) => c.trigger && !c.oracle.length],
  ["其他事实与本轮指令", (c) => !c.trigger && !c.oracle.length],
].map(([name, test]) => {
  const keys = Object.keys(cases).filter((key) => test(cases[key]));
  const correct = (arm) => keys.filter((key) => rows[arm + key].ok).length;
  return [
    name,
    ...["OB", "OC", "NB", "NC"].map((arm) => correct(arm) + "/" + keys.length),
    signed(correct("NC") - correct("NB"), 0),
  ];
});
put(
  "pairs",
  list(
    ["配置", "旧版通过", "新版通过", "旧版得分", "新版得分", "分差"],
    arms.map((a) => {
      const x = g["O" + a],
        y = g["N" + a];
      return [
        a + " " + labels[a],
        countPass(x),
        countPass(y),
        fmt(x.score),
        fmt(y.score),
        tone(y.passed - x.passed, signed(y.score - x.score)),
      ];
    }),
  ) +
    pairList([
      ["新版 C 对旧版 C", pair],
      ["新版 C 对新版 B", p["NC-NB"]],
      ["旧版 C 对旧版 B", p["OC-OB"]],
    ]) +
    `<p><strong class="good">新增完成</strong>　${taskNames(pair.winIds)}</p><p><strong class="bad">出现退步</strong>　${taskNames(pair.lossIds)}</p>` +
    "<h3>新版开搜索，多完成的 9 题来自哪里？</h3>" +
    list(["按任务要求拆分", "旧 B", "旧 C", "新 B", "新 C", "新 C 减新 B"], outcomeBreakdown) +
    "<p>10 道需要具体约定的题多完成 6 道，4 道查无记录的题多完成 4 道，其余任务少完成 1 道。</p>" +
    hint(
      "其中 4 道核查题，B 组也都答对了“未找到”，但没有搜索能力，无法满足核查要求。单看另外 17 题，新版 B 通过 7 道，C 通过 12 道，净增 5 道。",
    ),
);
put("cross", filters("x", cases) + '<div id="slice"></div>');
function renderCross() {
  const keys = select("x", cases).map(([k]) => k);
  function cmp(a, b) {
    let wins = 0,
      losses = 0,
      both = 0;
    keys.forEach((k) => {
      const u = rows[a + k].ok,
        v = rows[b + k].ok;
      if (u && v) both++;
      else if (u) wins++;
      else if (v) losses++;
    });
    return {
      wins,
      losses,
      both,
      neither: keys.length - wins - losses - both,
      net: wins - losses,
      delta: (100 * (wins - losses)) / keys.length,
    };
  }
  put(
    "slice",
    !keys.length
      ? hint("没有符合条件的任务。请放宽筛选条件。")
      : hint("共 " + keys.length + " 道主任务。分差以当前筛选题数为分母。") +
          pairList([
            ["新版 C 对旧版 C", cmp("NC", "OC")],
            ["新版 C 对新版 B", cmp("NC", "NB")],
            ["旧版 C 对旧版 B", cmp("OC", "OB")],
          ]) +
          hint("选中题号　" + ids(keys)),
  );
}
el("cross").onchange = renderCross;
el("cross").querySelector("button").onclick = () => {
  clear("x");
  renderCross();
};
renderCross();
const t = now.trigger;
const x = old.trigger;
const trMetrics = [
  ["首步同时有搜索和详情", "availability"],
  ["首步有搜索", "searchAvailability"],
  ["全部应查题的触发率", "recall"],
  ["首步有搜索时的触发率", "conditional"],
  ["无需查却调用", "falseRate"],
  ["触发精确率", "precision"],
  ["可选题实际调用", "optional"],
];
put(
  "trigger",
  `<p>新版在 ${t.availability.n} 道进入工作步的题中，有 <strong>${t.availability.hit} 道</strong>同时出现搜索和详情。应查的 ${t.recall.n} 道中实际查了 <strong>${t.tp} 道</strong>。直接作答的漏查也计入这个分母。两版在首步已有搜索工具的应查题上，都选择了搜索。</p>` +
    list(
      ["指标", "旧版 C", "新版 C"],
      [
        ...trMetrics.map(([k, v]) => [k, frac(x[v]), frac(t[v])]),
        ["触发 F1", fmt(x.f1, 3), fmt(t.f1, 3)],
      ],
    ) +
    more(
      "查看缺少入口、漏查和误查的题号",
      list(
        ["情形", "旧版 C", "新版 C"],
        [
          ["未进入工作步", "noWork"],
          ["工作步缺少入口", "unavailable"],
          ["漏查", "missed"],
          ["误查", "unnecessary"],
        ].map(([a, b]) => [a, ids(x[b]), ids(t[b])]),
        "prose",
      ),
    ) +
    hint(
      "候选目标为工作步可用率 100%，触发召回率至少 90%，误查率至多 10%。F1 只计算明确应查和无需查的题。",
    ),
);
function fixed(size, version = "N", mode = "online") {
  return panels.find((v) => v.size === size && v.version === version && v.mode === mode);
}
const fixedPair = (n) => [fixed(n, "O"), fixed(n)];
const at5 = (v) => v.at[5].found + "/" + v.n;
const full = (n) => fixedPair(n).map(at5).join(" → ");
put(
  "retrieval",
  cards(
    stat("100 条记忆", full(100), "在线找齐 · 目标至少 90%"),
    stat("1,000 条记忆", full(1000), "在线找齐 · 目标至少 80%"),
    stat(
      "真实对话",
      frac(now.vector.used).split(" · ")[0],
      "新版 C 搜索中有向量参与的次数 / 全部搜索次数",
    ),
  ) +
    `<p>固定查询中，查 100 条记忆时，向量实际参与从 ${fixed(100, "O").used}/17 升到 ${fixed(100).used}/17。扩大到 1,000 条时，新版仍有 ${17 - fixed(1000).at[5].found} 个查询未找齐。<strong>给向量更多时间可以恢复部分召回，两个规模的找齐率都低于目标。</strong></p><p>真实对话里，旧版 C 的 13 次搜索都没有用上向量。新版 C 有 16 次确认使用，另 1 次未取得完整回执。合并同题的多次搜索后，8 道需要查回具体约定的题，两版仍各找齐 7 道。</p>`,
);
bars(
  "recallPlot",
  ["100 条", "1,000 条"],
  [
    ["旧版在线", [100, 1000].map((n) => (100 * fixed(n, "O").at[5].found) / 17)],
    ["新版在线", [100, 1000].map((n) => (100 * fixed(n).at[5].found) / 17)],
    ["预计算", [100, 1000].map((n) => (100 * fixed(n, "N", "cached").at[5].found) / 17)],
  ],
  100,
  "%",
  1,
);
el("recallCaption").textContent =
  "各档使用同一套 17 条查询。1,000 条时新版有一次 Memory 读取异常，按未找齐计入。预计算组跳过现场生成向量，帮助区分搜索质量与服务等待的影响。";
const vName = { online: "在线", cached: "预计算", lexical: "词法＋标签" };
put(
  "probes",
  `<div class="filters">${pick("cap", "取前几条", { 5: "前 5 条", 3: "前 3 条", 1: "仅首条" })}${pick("gran", "记忆规模", { 100: "100 条 · 主实验", 1000: "1,000 条 · 主实验", 10: "10 条 · 独立补充" })}</div><div id="inspect"></div>` +
    more(
      "怎样区分没召回、排得低和服务异常？",
      `<p>下表列出新版在线组的失败查询。未进入任何一路，先检查检索词或候选覆盖。进入了候选却排不到前五，再检查排序。没有收到完整回执的查询单独标记。</p>` +
        list(
          ["规模", "固定查询", "缺口"],
          data.probes
            .filter(
              (q) =>
                q.batch === "main" &&
                q.version === "N" &&
                q.mode === "online" &&
                !q.required.every((k) => q.ranked.includes(k)),
            )
            .map((q) => [
              q.size,
              clean(q.query),
              q.error
                ? "服务读取失败"
                : q.required
                    .filter((k) => !q.ranked.includes(k))
                    .map(
                      (k) =>
                        clean(seeds[k]?.entity_tags?.[0] || k) +
                        (q.candidates.some((c) => c.id === k)
                          ? "已召回，排在第 " +
                            (q.candidates.findIndex((c) => c.id === k) + 1) +
                            " 位"
                          : "未进候选"),
                    )
                    .join("、"),
            ]),
          "prose",
        ),
    ) +
    more(
      "完整标签加权是否值得启用？",
      `<p>从 100 条记忆下的同一批授权候选出发，按完整标签匹配比例尝试 5 个权重。12 条调优查询先比较前五找齐数，再比较首位命中数，平局用更小权重。</p>` +
        list(
          ["权重", "调优集前五找齐", "首位命中"],
          rank.grid.map((q) => [q.weight, q.found + "/" + q.n, q.first + "/" + q.n]),
        ) +
        `<p>冻结权重 ${rank.after.weight} 后，5 条新查询的找齐数从 ${rank.before.found}/5 到 ${rank.after.found}/5。<strong>继续使用原排序。</strong>这批留出题原先已经全部找齐，后续需要更有区分度的查询。</p>`,
    ) +
    more(
      "为什么小规模结果要单列？",
      `<p>10 条记忆的首批 12 条固定查询中，采集程序把字典当对象读取，未保存可用结果。这里保留缺失标记，未重复请求。补充检查改用另一份 10 条记忆库，只运行原先未在该档测试的 5 条留出查询。它们与主实验的 17 条查询分开解读。</p>`,
    ),
);
el("cap").value = "5";
el("gran").value = "100";
function probeRows() {
  const k = el("cap").value,
    n = +el("gran").value;
  const parts = panels.filter((r) => r.size === n);
  put(
    "inspect",
    list(
      ["版本与检索方式", "找齐", "召回率", "精确率", "MRR", "nDCG", "向量参与"],
      parts.map((r) => {
        const z = r.at[k];
        return [
          (r.version === "N" ? "新版" : "旧版") + " " + vName[r.mode],
          z.found + "/" + r.n,
          pct(z.recall),
          pct(z.precision),
          fmt(z.rr, 3),
          fmt(z.ndcg, 3),
          r.mode === "lexical" ? "—" : r.used + "/" + r.n,
        ];
      }),
    ) +
      hint(
        "新版在线组有 " +
          fixed(n).vectorCandidates +
          " 次搜索取得向量候选，" +
          fixed(n).vectorTop5 +
          " 次至少有一条向量候选进入前五。候选也可能同时命中词法或标签。",
      ) +
      hint(
        "精确率的分母固定为 " +
          k +
          "。一条只需要 1 项背景的查询，即便首位就命中，前 5 精确率也只有 20%。搜索请求失败时本次命中记为零。",
      ) +
      more(
        "逐条看新版在线命中",
        list(
          ["用户查询", "必要记忆与名次", "向量"],
          data.probes
            .filter(
              (z) => z.size === n && z.version === "N" && z.mode === "online" && z.batch !== "lost",
            )
            .map((z) => [
              clean(z.query),
              z.required
                .map(
                  (key) =>
                    clean(seeds[key]?.entity_tags[0] || key) +
                    " · " +
                    (z.ranked.includes(key)
                      ? "第 " + (z.ranked.indexOf(key) + 1) + " 位"
                      : "未进前五"),
                )
                .join("，"),
              z.error ? "未知" : z.used ? "参与" : "降级",
            ]),
          "prose",
        ),
      ),
  );
}
el("gran").onchange = el("cap").onchange = probeRows;
probeRows();
function passedCell(row) {
  return row.ok ? tone(1, "通过") : tone(-1, clean(row.outcome));
}
const expectedContext = Object.keys(cases).filter((k) => cases[k].oracle.length);
const passes = (arm, keys) => keys.filter((k) => rows[arm + k].ok).length + "/" + keys.length;
const overrideCases = ["Q08", "H05", "V07"];
const variant = summary.controls;
put(
  "usage",
  `<p>给齐背景的 D 组在主任务中从 <b>${countPass(g.OD)}</b> 到 <b>${countPass(g.ND)}</b>。在 9 道额外变体里，从 <b>${countPass(variant.OD)}</b> 到 <b>${countPass(variant.ND)}</b>。</p>` +
    list(
      ["考察条件", "旧版 D", "新版 D"],
      [
        ["只看需要具体背景的主任务", passes("OD", expectedContext), passes("ND", expectedContext)],
        ["用户明确指定本次条件", passes("OD", overrideCases), passes("ND", overrideCases)],
        ["同级冲突 · 正序与反序", passes("OD", ["H03", "V09"]), passes("ND", ["H03", "V09"])],
      ],
    ) +
    hint(
      "主任务里有 4 道要求核查记录是否存在的题，当前工作区均无匹配项。D 组不开放搜索，无法完成这些核查。因此单看 10 道需要具体背景的主任务，两版都通过了 10 道。两版在 9 道变体里都只漏了同一道历史假设题，均因工作流执行中断。",
    ) +
    list(
      ["应用变体", "旧版 D", "新版 D"],
      Object.entries(controls).map(([k, c]) => [
        k + " " + clean(c.title),
        passedCell(rows["OD" + k]),
        passedCell(rows["ND" + k]),
      ]),
    ) +
    hint(
      "变体包含同一实绩不同目标、缺少目标、近期明确要求和历史经验冲突等。请在逐题对照中选择 D 组查看完整回答。",
    ) +
    list(
      ["自然对话实际读到的内容", "旧版 C", "新版 C"],
      [
        ["实际带入预加载背景的任务", "preloaded"],
        ["应查正例的搜索并集找齐", "searchCovered"],
        ["预加载、搜索和详情合计找齐", "covered"],
        ["给齐后回答内容正确", "afterCoverageAnswer"],
        ["给齐后完整通过", "afterCoverage"],
      ].map(([name, v]) => [name, frac(old.application[v]), frac(now.application[v])]),
    ) +
    hint(
      `新版按范围筛选背景，21 题合计带入 ${now.application.preloadedCount} 条，旧版为 ${old.application.preloadedCount} 条。搜索并集只要求现行条目。核对版本时，应用层还需要读到上一版。全部背景出现在请求中表示模型有机会使用，是否采纳还要核对最终回答。`,
    ),
);
const failed = Object.keys(cases).filter((k) => !rows["NC" + k].ok);
put(
  "delivery",
  `<div class="example"><b>从一条漏查追到最后一步</b><p>${clean(data.conclusion.example || "")}</p></div>` +
    (failed.length
      ? list(
          ["新版 C 未通过的题", "主要缺口", "复核结论"],
          failed.map((k) => [
            k + " " + clean(cases[k].title),
            clean(rows["NC" + k].outcome),
            clean(rows["NC" + k].note),
          ]),
          "prose",
        )
      : "<p>新版 C 完成了全部主任务。</p>"),
);
const pace = pair.medianDelta;
const timing = (q) => (q == null ? "—" : fmt(q) + " 秒");
const changeDollars = (x) => (x == null ? "未知" : signed(x) + "%");
put(
  "economy",
  `<p class="lead">新旧 C 有 ${pair.timed} 对可比执行时长，逐题相减的中位数是 <strong>${signed(pace)} 秒</strong>。新版更快 ${pair.faster} 题，更慢 ${pair.slower} 题，持平 ${pair.tied} 题。生成费用变化 <strong>${changeDollars(pair.costDeltaPct)}</strong>。</p>` +
    hint(data.conclusion.cost || "") +
    hint(
      "预先登记的观察线为配对中位耗时最多增加 10 秒、生成总费用最多增加 10%。本机服务负载有波动。各组时长按可用时间戳统计，配对差另算。",
    ),
);
bars(
  "speedPlot",
  arms,
  barsOf((z) => z.execution.p50),
  undefined,
  "",
  1,
);
bars(
  "costPlot",
  arms,
  barsOf((z) => z.cost.usd ?? z.cost.knownUsd),
  undefined,
  "",
  2,
);
const orderedArms = arms.flatMap((a) => ["O" + a, "N" + a]);
function costs(z) {
  return [
    z.execution.n,
    fmt(z.execution.p50),
    fmt(z.execution.p95),
    fmt(z.queue.p50),
    fmt(z.elapsed.p50),
    z.cost.metered + "/" + z.cost.sent,
    money(z.cost.usd ?? z.cost.knownUsd),
    money(z.cost.perPassUsd),
  ];
}
const costNames = [
  "有时长",
  "执行 P50",
  "执行 P95",
  "排队 P50",
  "全程 P50",
  "已计费调用",
  "已知费用",
  "每通过一题",
];
put(
  "bill",
  list(
    ["组别", ...costNames],
    orderedArms.map((a) => [title(a), ...costs(g[a])]),
  ) +
    hint(
      "时长单位为秒。全程从提交算起，执行从领取任务算起。配对差只用新旧都有时间戳的题。计费包含失败任务中的模型生成请求。未取得独立的向量账单，基础设施费用也未计入。",
    ) +
    list(
      ["对照", "配对中位差", "更快 / 更慢", "生成费用变化"],
      [
        ["新版 C 对旧版 C", pair],
        ["新版 C 对新版 B", p["NC-NB"]],
        ["旧版 C 对旧版 B", p["OC-OB"]],
      ].map(([k, z]) => [
        k,
        timing(z.medianDelta),
        z.faster + " / " + z.slower,
        changeDollars(z.costDeltaPct),
      ]),
    ) +
    more(
      "单看主动搜索的耗时和开销",
      list(
        ["C 组", "向量参与", "向量候选入选次数", "向量 P50", "检索 P50", "工具 P50", "缺少快照"],
        ["OC", "NC"].map((v) => {
          const s = g[v].vector;
          return [
            title(v),
            frac(s.used),
            s.vectorSelected,
            fmt(s.embeddingMs.p50, 0),
            fmt(s.searchMs.p50, 0),
            fmt(s.toolMs.p50, 0),
            s.missingTrace,
          ];
        }),
      ) +
        hint("工具计时单位为毫秒。向量参与分母为真实对话里的搜索调用，未取得快照的调用也保留。") +
        list(
          ["搜索行为", ...costNames],
          ["OC", "NC"].flatMap((v) =>
            ["yes", "no"].map((k) => [
              title(v) + (k === "yes" ? " · 调用" : " · 未调用"),
              ...costs(g[v].bySearch[k]),
            ]),
          ),
        ) +
        hint("任务复杂度会影响是否发起搜索。这里按有无调用分组，只描述本次使用情况。"),
    ),
);
const comparisons = {
  "NC-OC": "完整配置 · 新旧版本",
  "NC-NB": "新版 · 开搜索与仅预加载",
  "OC-OB": "旧版 · 开搜索与仅预加载",
  "NB-OB": "仅预加载 · 新旧版本",
  "NA-OA": "关闭记忆 · 新旧版本",
  "ND-OD": "给齐背景 · 新旧版本含变体",
  "NC-NA": "新版 · 完整与关闭",
  "OC-OA": "旧版 · 完整与关闭",
};
function rowPanel(arm, k) {
  const r = rows[arm + k];
  const search = r.recall.filter((e) => e.tool === "memory_search");
  const entries = r.recall
    .map((e) => {
      const text = e.items.map((key) => seeds[key]?.entity_tags?.join(" · ") || "历史干扰项");
      return `<p><b>${e.tool === "memory_get" ? "详情" : "搜索"}</b>　${clean(e.query)}${e.asOf ? " · 核对时点 " + clean(e.asOf) : ""}<br>${e.tool === "memory_get" ? "核对版本" : e.trace?.vector_used === true ? "混合检索" : e.trace?.vector_used === false ? "词法降级" : "未获完整回执"} · ${e.items.length} 条</p>${hint(clean(text.join("，")))}`;
    })
    .join("");
  return `<article><h3>${title(arm)}　${passedCell(r)}</h3><p>${clean(r.note)}</p>${hint("预加载 " + r.preload.length + " 条 · 搜索 " + search.length + " 次 · 读账 " + r.ledger_reads + " 次")}${hint(timing(r.execution_s) + " · 生成 " + (r.sent === r.metered ? money(r.micro_usd / 1e6) : "计费不全"))}
 ${r.preload.length ? more("查看实际提供的背景", r.preload.map((id) => "<p>" + clean(seeds[id]?.content || "历史干扰项") + "</p>").join("")) : ""}
 ${entries ? more("查看搜索与详情", entries) : ""}
 ${r.answer ? `<pre tabindex="0">${clean(r.answer)}</pre>` : hint("没有可读的最终回答。")}</article>`;
}
put(
  "compare",
  `<div class="filters">${pick("pair", "选择对照", comparisons)}${pick("filter", "按结果筛选", { all: "全部结果", win: "新增完成", loss: "退步", fail: "均未通过", pass: "均通过" })}</div><div id="results"></div>`,
);
function answers() {
  const [a, b] = el("pair").value.split("-");
  const sub = Object.entries(a === "ND" ? tasks : cases)
    .map(([k, c]) => {
      const y = +rows[a + k].ok,
        x = +rows[b + k].ok;
      return { k, c, state: y > x ? "win" : y < x ? "loss" : x ? "pass" : "fail" };
    })
    .filter((v) => el("filter").value === "all" || el("filter").value === v.state);
  const names = { win: "新增完成", loss: "退步", fail: "均未通过", pass: "均通过" };
  put(
    "results",
    hint(
      "共 " +
        sub.length +
        " 道 · 左侧为 " +
        title(b) +
        "，右侧为 " +
        title(a) +
        "。窄屏按先后顺序显示。",
    ) +
      sub
        .map(({ k, c, state }) =>
          card(
            k,
            c,
            `<div class="duo">${rowPanel(b, k)}${rowPanel(a, k)}</div>`,
            tone(state === "win" ? 1 : state === "loss" ? -1 : 0, names[state]),
          ),
        )
        .join(""),
  );
}
el("compare").onchange = answers;
answers();
const comparable = Object.keys(cases).filter((k) =>
  ["OC", "NC"].every((arm) => rows[arm + k].status === "completed"),
);
const wins = (a) => comparable.filter((k) => rows[a + k].ok).length;
const conf = (z) => `${signed(z.ci95[0])} 到 ${signed(z.ci95[1])} 分`;
put(
  "boundary",
  `<div class="example"><strong>${clean(data.conclusion.title)}</strong><p>${clean(data.conclusion.body)}</p></div>
<p>${clean(data.conclusion.advice)}</p>
<h3>分差有多稳定？</h3>` +
    list(
      ["独立意图", "题数", "分差", "95% 区间", "精确检验 p"],
      [
        ["全部", pair],
        ["回归", pair.slices.Q],
        ["留出", pair.slices.H],
      ].map(([k, z]) => [k, z.n, signed(z.delta), conf(z), fmt(z.p, 3)]),
    ) +
    `<p>本轮每题每组只执行一次。区间按业务意图做配对重抽样，精确检验只比较新增和退步的题数。留出集只有 9 道，题型比例由评测设计决定，结论只覆盖这批任务。</p>
<p><b>运行异常敏感性检查</b>　两版 C 都正常结束的 ${comparable.length} 道题中，旧版通过 ${wins("OC")} 道，新版通过 ${wins("NC")} 道。主分数仍按全部 21 道计算。</p><p>${clean(data.conclusion.scope || "")}</p>` +
    more(
      "查看本轮执行条件与限制",
      `<p>新旧版本各 93 次提交，各组隔离运行库，逐题独立会话和运行编号。186 个任务中 178 个正常结束，6 个失败，2 个清理未确认。1,548 次实际发出的生成请求均使用指定模型且有计费记录。关闭组的 Memory 请求计数为 ${data.audit.disabledReads}。两版 B 与 C 实际进入模型的预加载条目集合分别有 ${data.audit.sameO}、${data.audit.sameN} 对相同，包含双方均为空的任务。未进入相同阶段时，模型实际收到的材料可能不同。</p>
<p>每个服务最多同时处理 3 道题。初期每组最多提交 5 道未结束的题。出现资源压力后先收紧为 1 道，再稳定为 2 道。执行时间包含模型等待、工具和调度开销。异常结束缺少时间戳时只计入通过率和已知成本。对高负载下的失败，尚需在负载稳定的环境复验。</p>
<p>两次独立的 AI 评阅均隐藏组别和版本，核对匿名答案与参考条件。186 份答卷的内容判断一致。130 份回答内容符合要求，另核对操作记录后，有 24 份缺少必需的搜索核查。跨工作区记录和已替换的旧版按不同权限规则校验。成本题在评测前用受限连接核实了无权读取。模型实际可见的权限信号有限，两版都报对了收入，也都没有明确确认成本权限。</p>`,
    ),
);
if (location.protocol === "file:") {
  const markdown = document.querySelector('a[href="evaluation-report.md"]');
  if (location.pathname.endsWith("/EVAL_REPORT.html")) markdown.href = "EVAL_REPORT.md";
  document.querySelectorAll("#limits a").forEach((a) => (a.hidden = true));
}
el("print").onclick = () => window.print();
if (window.ResizeObserver) {
  const watchSize = new ResizeObserver(() => chartList.forEach((c) => c.resize()));
  watchSize.observe(document.querySelector("main"));
} else window.addEventListener("resize", () => chartList.forEach((c) => c.resize()));
const links = Array.from(document.querySelectorAll("nav a"));
function setActive() {
  const current =
    links.filter((a) => el(a.hash.substring(1)).getBoundingClientRect().top < 116).pop() ||
    links[0];
  links.forEach((a) =>
    a === current ? a.setAttribute("aria-current", "location") : a.removeAttribute("aria-current"),
  );
}
window.addEventListener("scroll", setActive, { passive: true });
setActive();
