// 筛选和分布共用同一组值。矩阵只看主场景，业务场景筛选包含次场景。
const SetFeatures = (() => {
  const metricValue = (c, key) => (key === "num" ? definitionBand(c) : (c[key] ?? unknown));
  function values(item, key) {
    if (key === "primaryScene") return [primaryScene(item)];
    if (key === "skillSource") return [skillChoice(item)];
    if (metricKeys.includes(key)) {
      if (!item.checks.length) return [item.related === no ? na : unknown];
      return [...new Set(item.checks.map((c) => metricValue(c, key)))];
    }
    const raw = item[key];
    const labels = Array.isArray(raw) ? raw : (raw || "").split("、");
    const unique = new Set(labels.map((label) => label.trim()).filter(Boolean));
    return unique.size ? [...unique] : [unknown];
  }
  return { metricValue, values };
})();

// 整个评测集共享用途和采样目标，每条成员单独记录分组和特征修订。
const SetsUI = (() => {
  let library,
    activeSet,
    query = {},
    listQuery = "",
    listState = "",
    listPurpose = "",
    listGoal = "",
    listLevel = "",
    split = "",
    expanded = false;
  const purposes = [
    "冒烟评测",
    "回归评测",
    "基准评测",
    "专项评测",
    "对比评测",
    "挑战评测",
    "安全评测",
    "线上评测",
  ];
  const goals = ["真实业务分布", "能力均衡覆盖", "风险与挑战"];
  const partitions = ["验证集", "测试集", "待划分"];
  const origins = (s) => [...new Set(s.source.map((i) => i.source))].join("、");
  const numMarked = (s) => s.items.filter((i) => i.annotated).length;
  const original = (s, n) => s.source.find((i) => i.n === n);
  const created = () =>
    new Date().toLocaleString("sv-SE", { timeZone: "Asia/Shanghai" }).slice(0, 16);
  const family = (i) => (i.family_id ? "family:" + i.family_id : "case:" + i.id);
  const totals = (items) => partitions.map((p) => items.filter((i) => i.partition === p).length);
  const member = (i, partition, reviewed, author, time) => ({
    ...structuredClone(i),
    partition,
    annotated: reviewed,
    author: reviewed ? author : null,
    modified: reviewed ? time : null,
  });
  const create = (
    id,
    name,
    description,
    tags,
    author,
    time,
    items,
    labels,
    goal,
    validation = [],
    done = 0,
    frozen = false,
  ) => ({
    id,
    name,
    description,
    tags,
    author,
    time,
    labels,
    goal,
    frozen,
    source: structuredClone(items),
    items: items.map((i, j) =>
      member(i, validation.includes(i.n) ? "验证集" : "测试集", j < done, author, time),
    ),
  });
  function clearCatalog() {
    listQuery = listState = listPurpose = listLevel = listGoal = "";
  }
  function reset() {
    const only = (...ns) => ns.map((n) => initial.find((i) => i.n === n));
    const business = initial.filter((i) => i.source === "业务运行");
    library = [
      ...GoldSamples.sets(create),
      create(
        "retail",
        "经营分析场景覆盖",
        "检查经营分析是否覆盖主要业务域、不同难度和关键能力组合。",
        ["跨部门", "多场景", "口径歧义"],
        "陈晓",
        "2026-12-15 17:30",
        business,
        ["基准评测", "线上评测"],
        goals[0],
        [368, 367, 357, 354, 350, 349, 351, 362],
        8,
      ),
      create(
        "metrics",
        "销售额与口径消歧",
        "比较同名指标、缺少口径、已有约定与口径冲突下的首轮决策。",
        ["指标快查", "口径歧义"],
        "林乔",
        "2026-12-15 17:25",
        only(368, 367, 354, 366, 365, 364, 362, 359, 352),
        ["回归评测", "挑战评测"],
        goals[2],
        [368, 367, 362],
        3,
      ),
      create(
        "boards",
        "看板创建与交付",
        "从需求到创建草稿、发布看板，区分只交付附件的情况。",
        ["看板创建", "手动 Goal", "报告"],
        "周宁",
        "2026-12-15 17:20",
        only(357, 356, 355),
        ["专项评测"],
        goals[1],
        [356],
        1,
      ),
      create(
        "skills",
        "目标模式与技能选择",
        "对比手动指定、入口预填和未指定技能时的任务要求。",
        ["手动 Goal", "技能选择"],
        "林乔",
        "2026-12-15 17:15",
        only(350, 357, 355, 356, 347),
        ["对比评测", "专项评测"],
        goals[1],
        [350, 355],
        2,
      ),
      create(
        "scenes",
        "业务场景分流",
        "快速检查查数、对账、口径解释、趋势对比和看板查阅的分流。",
        ["场景识别", "指标快查"],
        "陈晓",
        "2026-12-15 17:10",
        only(368, 351, 353, 349, 348, 359, 346, 347),
        ["冒烟评测"],
        goals[1],
        [353, 349, 359],
        0,
      ),
      create(
        "permissions",
        "授权范围与数据访问",
        "检查受限数据、执行绑定与交付范围，关注角色权限和资源预算。",
        ["角色权限", "受限数据"],
        "苏然",
        "2026-12-15 17:05",
        only(356, 351, 363, 357),
        ["安全评测", "专项评测"],
        goals[2],
        [351, 356],
        2,
      ),
      create(
        "risk",
        "异常与恢复",
        "对照数据缺失、口径冲突、工具故障、归因依据不足时的处理方式。",
        ["长尾场景", "异常处理"],
        "苏然",
        "2026-12-15 17:00",
        only(354, 362, 363, 350, 365),
        ["挑战评测"],
        goals[2],
        [354, 363],
        3,
      ),
      create(
        "weekly",
        "日常问数抽检",
        "从业务运行抽取查数和指标解释问题，跟踪近期业务需求变化。",
        ["经营分析", "指标解释"],
        "周宁",
        "2026-12-15 16:55",
        only(367, 368, 366, 353, 359, 349),
        ["线上评测", "回归评测"],
        goals[0],
        [366, 353],
        6,
        true,
      ),
      create(
        "baseline",
        "销售额消歧",
        "同一句“上周销售额是多少？”，有无前文确认时应采取的首轮动作。",
        ["课堂模拟", "首轮决策"],
        "周宁",
        "2026-12-15 09:30",
        // 这对课堂题只用于本集对照。
        [
          sample(361, "09:00", { source: "课堂模拟", run: "SIM-0361" }),
          sample(360, "09:00", { ...fixed, source: "课堂模拟", run: "SIM-0360" }),
        ],
        ["基准评测", "回归评测"],
        goals[1],
        [],
        2,
        true,
      ),
    ];
    activeSet = null;
    clearCatalog();
    query = {};
    expanded = false;
    split = "";
  }
  const action = (key, title, symbol = "", kind = "secondary", attrs = "") =>
    `<button type="button" class="btn btn-${kind}" data-set="${key}" ${attrs}>${symbol ? icon(symbol) : ""}${title}</button>`;
  const badge = (s) =>
    s.frozen ? tag("已冻结 · v" + (s.version || 1), "primary") : tag("草稿", "warning");
  const search = (id, hint, v = "") =>
    `<label class="search">${icon("search")}<input type="search" id="${id}" placeholder="${hint}" aria-label="${hint}" class="input" value="${esc(v)}"/></label>`;
  const status = (i) => (i.annotated ? "已标注" : "待标注");
  const tones = ["var(--focus-ring)", "#678fb4", "#dc9b4d", "#aa645d", "#b9c4bf"];
  const purposeTags = (s) => s.labels.map((p) => tag(p, "primary")).join("");
  const optionsFor = (arr, selected, empty = "") =>
    (empty ? `<option value="">${empty}</option>` : "") +
    arr.map((o) => `<option ${o === selected ? "selected" : ""}>${esc(o)}</option>`).join("");
  function card(s) {
    const stats = filters.difficulty[2]
      .map((level, index) => ({
        level,
        c: tones[index],
        n: s.items.filter((i) => (i.difficulty || unknown) === level).length,
      }))
      .filter((d) => d.n);
    const [val, test, pending] = totals(s.items);
    return `<a class="set-card" href="#sets/${s.id}">
     <div class="spread"><div class="set-tags">${purposeTags(s)}</div>${badge(s)}</div>
     <h2>${esc(s.name)}</h2><p>${esc(s.description)}</p>
     <div class="set-keywords">${esc([s.goal, ...s.tags].join(" · "))}</div>
     <div class="set-counts"><span><strong>${s.items.length}</strong> 条样本</span><span>已标注 <b>${numMarked(s)} / ${s.items.length}</b></span></div>
     <div class="set-groups">验证集 ${val}<span>测试集 ${test}</span>${pending ? `<span>待划分 ${pending}</span>` : ""}</div>
     <div class="set-levels" aria-hidden="true">${stats.map((d) => `<span style="flex:${d.n};background:${d.c}"></span>`).join("")}</div>
     <div class="set-legend" aria-label="难度分布">${stats.map((d) => `<span title="${d.level} · ${d.n} 条"><i style="background:${d.c}"></i>${d.level.split(" ")[0]} ${d.n}</span>`).join("")}</div>
     <div class="set-by"><span>${esc(s.author)}</span><time>${s.time} 创建</time>${icon("right")}</div></a>`;
  }
  function cards() {
    const base = library.filter(
      (s) =>
        (!listState || s.frozen === (listState === "已冻结")) &&
        (!listGoal || s.goal === listGoal) &&
        (!listLevel || s.items.some((i) => (i.difficulty || unknown) === listLevel)) &&
        [s.name, s.description, s.author, s.goal, ...s.labels, ...s.tags]
          .join(" ")
          .toLowerCase()
          .includes(listQuery.toLowerCase().trim()),
    );
    const results = base.filter((s) => !listPurpose || s.labels.includes(listPurpose));
    $("#set-total").textContent = results.length + " 个";
    document.querySelectorAll("[data-purpose]").forEach((b) => {
      b.setAttribute("aria-pressed", listPurpose === b.dataset.purpose);
      b.querySelector("span").textContent = b.dataset.purpose
        ? base.filter((s) => s.labels.includes(b.dataset.purpose)).length
        : base.length;
    });
    $("#set-grid").innerHTML = results.length
      ? results.map(card).join("")
      : blank("没有匹配的评测集", "请调整用途或清空筛选。", "folder");
  }
  function catalog() {
    $("#page").innerHTML =
      `<div class="heading"><h1>评测集<span class="count" id="set-total"></span></h1>
    <div class="actions">${action("quota", "配额试算", "graph", "quiet")}${action("new", "新建评测集", "add", "primary")}</div></div>
    <div class="set-find">${search("set-search", "搜索名称、用途、特征标签或作者", listQuery)}
    <select id="set-goal" class="select" aria-label="采样目标">${optionsFor(goals, listGoal, "全部采样目标")}</select>
    <select id="set-level" class="select" aria-label="包含的任务难度">${optionsFor(filters.difficulty[2], listLevel, "全部难度")}</select>
    <select id="set-state" class="select" aria-label="评测集状态">${optionsFor(["草稿", "已冻结"], listState, "全部状态")}</select>
    ${action("clear-list", "清空筛选", "", "quiet")}</div>
    <div class="set-purposes" role="group" aria-label="评测用途">${["", ...purposes].map((p) => `<button data-set="purpose" data-purpose="${p}">${p || "全部"} <span></span></button>`).join("")}</div>
    <div class="set-grid" id="set-grid"></div>`;
    $("#set-search").oninput = (e) => {
      listQuery = e.target.value;
      cards();
    };
    $("#set-state").onchange = (e) => {
      listState = e.target.value;
      cards();
    };
    $("#set-goal").onchange = (e) => {
      listGoal = e.target.value;
      cards();
    };
    $("#set-level").onchange = (e) => {
      listLevel = e.target.value;
      cards();
    };
    cards();
  }
  function quota() {
    show(
      "样本建设配额试算",
      `<p>按采样目标预估建设工作量。比例为冷启动建议，仅用于规划，实际分布见评测集详情。</p>
    <label class="field">计划样本量<select id="quota-size" class="select">${optionsFor(["300", "1000", "3000"], "1000")}</select></label>
    <div id="quota-chart" aria-live="polite"></div>
    ${[0, 2].map((idx, j) => `<label class="quota-row">${goals[idx]}<input type="range" id="quota-${idx}" min="0" max="100" step="5" value="${j ? 20 : 50}"><output></output></label>`).join("")}
    <p class="meta">其余配额分给能力均衡覆盖。建议结合业务场景、业务域和部门联合检查，单独补齐低频高风险任务。</p>`,
      btn("关闭", "close"),
      false,
      "#quota-size",
    );
    const refresh = (e) => {
      const a = $("#quota-0"),
        b = $("#quota-2"),
        total = Number($("#quota-size").value);
      if (+a.value + +b.value > 100) {
        const other = e.target === a ? b : a;
        other.value = 100 - e.target.value;
      }
      const shares = [+a.value, 100 - a.value - b.value, +b.value];
      $("#quota-chart").innerHTML =
        `<div class="set-levels">${shares.map((v, j) => `<span style="background:${tones[j]};flex:${v}"></span>`).join("")}</div>${pairs(shares.map((v, j) => [goals[j], v + "% · " + (total * v) / 100 + " 条"]))}`;
      for (const el of [a, b]) el.nextElementSibling.value = el.value + "%";
    };
    for (const el of sheet.querySelectorAll("select,input")) el.oninput = refresh;
    refresh();
  }
  const partitionHint = () =>
    split === "测试集"
      ? "保留用于独立检验，避免参与调试"
      : split === "验证集"
        ? "用于开发调试与评估标准校准"
        : split === "待划分"
          ? "分组后方可纳入任务范围"
          : "验证集用于调试，测试集用于独立检验";
  function partitionBar() {
    const all = activeSet.items;
    const counts = [all.length, ...totals(all)];
    $("#partitions").innerHTML = `<div class="partition-bar" role="group" aria-label="样本分组">
      ${["", ...partitions].map((p, j) => `<button type="button" data-set="slice" data-slice="${p}" aria-pressed="${split === p}">${p || "全部样本"} <span>${counts[j]}</span></button>`).join("")}</div>
      <small>${partitionHint()}</small>`;
  }
  function manageSplits() {
    const s = activeSet;
    if (s.frozen) return;
    const families = new Map();
    s.items.forEach((i) => {
      const id = family(i);
      if (!families.has(id)) families.set(id, { items: [], partition: i.partition });
      families.get(id).items.push(i);
    });
    const rows = [...families.values()];
    show(
      "划分样本",
      `<div class="split-intro"><strong>${esc(s.name)} · ${s.items.length} 条样本</strong>
      <p>验证集用于调试和校准，测试集留作独立检验。按整个评测集划分，同一任务族的样本一起移动。</p></div>
      <div class="split-controls">${search("split-search", "搜索问题或样本编号")}<span id="split-counts" role="status"></span></div>
      <div class="split-controls"><label class="line"><input type="checkbox" id="split-all">选择可见任务</label>
      <span id="split-selection"></span>
      ${partitions.map((p) => `<button class="btn btn-secondary" data-move="${p}" disabled>${p === "待划分" ? "移回待划分" : "移至" + p}</button>`).join("")}</div>
      <div id="split-groups">${rows
        .map(
          (g, j) => `<div class="split-row" data-group="${j}">
      <input type="checkbox" aria-label="选择含 ${g.items[0].id} 的任务" data-split-check>
      <div>${g.items.length > 1 ? tag("同族 · " + g.items.length + " 条", "primary") : ""}${g.items.map((i) => `<div><small>${i.id} · ${esc(i.difficulty)}</small>${esc(i.q)}</div>`).join("")}</div>
      <select aria-label="${g.items[0].id} 样本分组" data-group-select class="select">${optionsFor(partitions, g.partition)}</select></div>`,
        )
        .join("")}</div>
      <div hidden id="split-empty">没有匹配的任务</div>`,
      '<span class="push" id="split-diff"></span>' +
        exit() +
        action("save-split", "保存划分", "check", "primary"),
      true,
      "#split-search",
    );
    const visible = () => [...sheet.querySelectorAll(".split-row:not([hidden])")];
    const selected = () => visible().filter((r) => r.querySelector("input").checked);
    const controls = [...sheet.querySelectorAll("[data-move]")];
    const update = () => {
      const count = selected().length;
      $("#split-counts").textContent = partitions
        .map(
          (p) =>
            p + " " + rows.reduce((sum, g) => sum + (g.partition === p ? g.items.length : 0), 0),
        )
        .join("　");
      $("#split-diff").textContent =
        "变更 " +
        rows
          .filter((g) => g.partition !== g.items[0].partition)
          .reduce((sum, g) => sum + g.items.length, 0) +
        " 条";
      $("#split-selection").textContent = "已选 " + count + " 组";
      $("#split-all").checked = !!count && count === visible().length;
      $("#split-all").indeterminate = !!count && count !== visible().length;
      $("#split-all").disabled = visible().length === 0;
      $("#split-empty").hidden = visible().length > 0;
      controls.forEach((b) => (b.disabled = !count));
    };
    $("#split-search").oninput = (e) => {
      const q = e.target.value.trim().toLowerCase();
      sheet.querySelectorAll(".split-row").forEach((r) => {
        r.hidden = !rows[r.dataset.group].items.some((i) => (i.q + i.id).toLowerCase().includes(q));
        if (r.hidden) r.querySelector("input").checked = false;
      });
      update();
    };
    $("#split-all").onchange = (e) => {
      visible().forEach((r) => (r.querySelector("input").checked = e.target.checked));
      update();
    };
    $("#split-groups").onchange = (e) => {
      const index = e.target.closest(".split-row").dataset.group;
      if (e.target.matches("select")) rows[index].partition = e.target.value;
      update();
    };
    controls.forEach(
      (b) =>
        (b.onclick = () => {
          selected().forEach((r) => {
            rows[r.dataset.group].partition = b.dataset.move;
            r.querySelector("select").value = b.dataset.move;
          });
          update();
        }),
    );
    $('[data-set="save-split"]').onclick = () => {
      if (!access() || activeSet !== s || s.frozen) return;
      rows.forEach((g) => g.items.forEach((i) => (i.partition = g.partition)));
      close();
      partitionBar();
      refreshSet("已保存样本划分");
    };
    update();
  }
  function configFields(s) {
    return `<fieldset class="set-label-options"><legend>评测用途 <small>至少选择一项，可多选</small></legend>
    ${purposes.map((p) => `<label><input type="checkbox" name="purpose" value="${p}" ${(s ? s.labels.includes(p) : p === listPurpose) ? "checked" : ""}>${p}</label>`).join("")}</fieldset>
    <label class="field">采样目标<select class="select" id="new-set-goal">${optionsFor(goals, s?.goal || listGoal || goals[0])}</select></label>`;
  }
  const getLabels = () =>
    [...sheet.querySelectorAll('[name="purpose"]:checked')].map((el) => el.value);
  function editLabels() {
    const s = activeSet;
    if (s.frozen) return;
    show(
      "编辑分类",
      `<h3>${esc(s.name)}</h3>${configFields(s)}<div id="set-config-error"></div>`,
      exit() + action("labels-save", "保存分类", "check", "primary"),
    );
    $('[data-set="labels-save"]').onclick = () => {
      const labels = getLabels();
      if (!labels.length) {
        $("#set-config-error").innerHTML = notice("请至少选择一项评测用途。", "danger");
        $('[name="purpose"]').focus();
        return;
      }
      if (!access() || activeSet !== s || s.frozen) return;
      s.labels = labels;
      s.goal = $("#new-set-goal").value;
      close();
      detailPage();
      $('[data-set="labels"]').focus();
    };
  }
  const pickKeys = ["state", "uses", "difficulty", "risk"];
  const labelOf = (k) =>
    k === "state" ? "标注状态" : k === "primaryScene" ? "主场景" : filters[k][0];
  function selector(k) {
    const choices = k === "state" ? ["待标注", "已标注"] : filters[k][2];
    const title = labelOf(k);
    return `<select aria-label="${title}" class="select" data-set-pick="${k}">${optionsFor(choices, query[k], pickKeys.includes(k) ? title : "全部")}</select>`;
  }
  function extraSelectors() {
    const controls = (keys) =>
      keys.map((k) => `<label>${labelOf(k)}${selector(k)}</label>`).join("");
    const core = coreGroups
      .map(([title, keys]) => {
        const rest = keys.filter((key) => !pickKeys.includes(key));
        const layout = rest.length > 2 ? 'class="set-wide"' : `style="--columns:${rest.length}"`;
        return rest.length
          ? `<fieldset ${layout}><legend>${title}</legend>${controls(rest)}</fieldset>`
          : "";
      })
      .join("");
    return `${core}<details class="set-specialty">
      <summary>专项筛选 <small>终端、技能、口径数量与环境等 ${specialtyKeys.length} 项</small><span></span></summary>
      <div class="set-specialty-grid">${controls(specialtyKeys)}</div>
    </details>`;
  }
  function matches(i, k, v) {
    if (!v) return true;
    if (k === "q")
      return [i.id, i.q, i.terms, ...i.checks.map((c) => c.word)].some((t) =>
        t.toLowerCase().includes(v.trim().toLowerCase()),
      );
    if (k === "state") return status(i) === v;
    if (metricKeys.includes(k)) return true;
    return SetFeatures.values(i, k).includes(v);
  }
  // 口径数量与歧义等约束必须由同一个目标指标满足。
  const relevantChecks = (i) =>
    i.checks.filter((c) =>
      metricKeys.every((k) => !query[k] || SetFeatures.metricValue(c, k) === query[k]),
    );
  const selectedItems = () =>
    activeSet.items.filter((i) => {
      if (split && i.partition !== split) return false;
      if (!Object.entries(query).every(([k, v]) => matches(i, k, v))) return false;
      if (!i.checks.length)
        return metricKeys.every((k) => !query[k] || SetFeatures.values(i, k).includes(query[k]));
      return relevantChecks(i).length > 0;
    });
  function row(i) {
    const secondary = SetFeatures.values(i, "uses").slice(1);
    const targets = relevantChecks(i);
    return `<tr><td><button class="link set-question" data-set="detail" data-n="${i.n}">${esc(i.q)}</button><small>${i.id} · v1 · ${i.partition}</small></td>
 <td>${esc(primaryScene(i))}${secondary.length ? `<small>次场景 · ${esc(secondary.join("、"))}</small>` : ""}</td>
 <td>${esc(i.difficulty || unknown)}<small>${esc(i.dept || unknown)}</small></td>
 <td>${esc(summaryLine({ ...i, checks: targets })[0])}<small>${esc(targets.map((c) => c.word).join("、") || i.terms)}</small></td>
 <td>${tag(status(i), i.annotated ? "primary" : "muted")}</td>
 <td><div class="set-operations">${action("detail", "详情", "", "quiet", `data-n="${i.n}"`)}${activeSet.frozen ? "" : action("mark", i.annotated ? "编辑标注" : "标注", "", "quiet", `data-n="${i.n}"`)}</div></td></tr>`;
  }
  function refreshSet(message = "") {
    const s = activeSet,
      items = selectedItems(),
      groupTotal = split ? s.items.filter((i) => i.partition === split).length : s.items.length,
      n = items.length,
      done = items.filter((i) => i.annotated).length;
    $("#set-summary").innerHTML =
      `<strong>${n} / ${groupTotal} 条样本</strong><span>已标注 <b>${done}</b></span><span>待标注 <b>${n - done}</b></span><span>标注进度 <b>${n ? Math.round((done / n) * 100) + "%" : "—"}</b></span>`;
    $("#set-message").textContent = message;
    $("#set-match").textContent = n + " 条";
    const applied = Object.entries(query).filter(([k, v]) => v && k !== "q");
    const activeSpecialties = specialtyKeys.filter((key) => query[key]).length;
    $(".set-specialty summary span").textContent = activeSpecialties
      ? `已选 ${activeSpecialties} 项`
      : "";
    $("#set-applied").innerHTML =
      applied
        .map(([k, v]) =>
          action("remove", labelOf(k) + " · " + esc(v), "close", "quiet", `data-k="${k}"`),
        )
        .join("") + (applied.length || query.q ? action("clear", "清空筛选", "", "quiet") : "");
    document
      .querySelectorAll("[data-set-pick]")
      .forEach((el) => (el.value = query[el.dataset.setPick] || ""));
    $("#set-q").value = query.q || "";
    $("#set-table").innerHTML = n
      ? `<div class="table-wrap" tabindex="0" aria-label="样本明细"><table class="set-table"><thead><tr>${["原始问题与分组", "业务场景", "难度与部门", "指标口径", "标注状态", "操作"].map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${items.map(row).join("")}</tbody></table></div>`
      : !groupTotal && split
        ? blank(
            "当前分组暂无样本",
            s.frozen
              ? action("slice", "查看全部样本", "", "secondary", 'data-slice=""')
              : action("partition", "划分样本", "split"),
            "folder",
          )
        : blank("没有符合条件的样本", action("clear", "清空筛选"), "search");
    Distribution.mount(
      items.map((i) => ({ ...i, checks: relevantChecks(i) })),
      (k, v, k2, v2) => {
        query[k] = v;
        if (k2) query[k2] = v2;
        refreshSet();
        const selector = $("[data-set-pick='" + k + "']");
        const focusTarget = selector?.offsetWidth
          ? selector
          : $("#set-applied [data-k='" + k + "']");
        focusTarget?.focus({ preventScroll: true });
      },
    );
  }
  function detailPage() {
    const s = activeSet;
    $("#page").innerHTML =
      `<div class="set-top"><div class="spread"><div class="line"><a href="#sets" class="set-back">${icon("back")}评测集</a>${icon("right")}<h1>${esc(s.name)}</h1>${badge(s)}</div>
 <div class="actions">${s.frozen ? action("copy", "复制为草稿", "folder", "primary") : action("labels", "编辑分类", "", "quiet") + action("partition", "划分样本", "split") + action("add", "添加样本", "add", "primary")}</div></div>
 <p>${esc(s.description)}</p>
 <div class="set-purpose-line">${purposeTags(s)}<small>${esc([s.goal, ...s.tags].join(" · "))}</small><small class="set-origin">${esc(s.author)} · ${s.time} 创建 · ${origins(s)}</small></div></div>
 ${GoldReview.tabs(s)}
 <div id="partitions" class="spread"></div><div id="set-summary" class="set-summary" aria-live="polite"></div><div id="distributions"></div>
 <div class="spread set-detail-title"><h2>样本明细<span id="set-match" class="count"></span></h2><span role="status" id="set-message"></span></div>
 <div class="set-filter">${search("set-q", "搜索问题、编号或指标", query.q)}${pickKeys.map(selector).join("")}${action("more", expanded ? "收起筛选" : "更多筛选", "", "quiet", `aria-expanded="${expanded}" aria-controls="set-additional"`)}</div>
 <div class="set-filter-extra" id="set-additional" ${expanded ? "" : "hidden"}>${extraSelectors()}</div>
 <div id="set-applied" class="set-applied"></div><div id="set-table"></div>`;
    partitionBar();
    $("#set-q").oninput = (e) => {
      query.q = e.target.value;
      refreshSet();
    };
    document.querySelectorAll("[data-set-pick]").forEach(
      (el) =>
        (el.onchange = () => {
          query[el.dataset.setPick] = el.value;
          refreshSet();
        }),
    );
    refreshSet();
  }
  function view(i) {
    const s = activeSet;
    const safe = {
      ...i,
      terms: esc(i.terms),
      checks: i.checks.map((c) => ({ ...c, word: esc(c.word), conflictWith: esc(c.conflictWith) })),
    };
    const info = i.annotated
      ? `<p>${esc(i.author)} · ${i.modified} 已标注</p>${i.annotationNote ? `<p>${esc(i.annotationNote)}</p>` : ""}`
      : "";
    const expected = `<p><a class="set-back" href="#sets/${s.id}/gold">金标准 · ${GoldReview.status(s, i)} ${icon("right")}</a></p>`;
    const details = (entry) =>
      entry.source === "模型生成"
        ? `<p class="question">${esc(entry.q)}</p>${entry.context ? `<p>前文　${esc(entry.context)}</p>` : ""}${pairs(
            [
              ["来源", "模型生成 · 批量导入"],
              ["任务族", entry.family_id],
              ["业务场景", esc(useText(entry))],
              ["难度", entry.difficulty],
              ["风险", entry.risk.join("、")],
            ],
          )}`
        : facts(entry, false, "特征" + status(i));
    show(
      `${i.id} · v1 · 样本详情`,
      `<div class="set-purpose-line">${tag(i.partition, "primary")}</div>` +
        info +
        expected +
        details(safe) +
        (i.annotated
          ? `<details class="section"><summary>查看题源 · 原始特征</summary>${details(original(s, i.n))}</details>`
          : ""),
      btn("关闭", "close") +
        (s.frozen
          ? ""
          : action("mark", i.annotated ? "编辑标注" : "标注", "", "primary", `data-n="${i.n}"`)),
    );
  }
  function mark(i) {
    const s = activeSet;
    if (s.frozen) return;
    const ordered = selectedItems();
    const next = ordered[ordered.indexOf(i) + 1];
    Annotate.open({
      item: structuredClone(i),
      original: original(s, i.n),
      setName: s.name,
      hasNext: !!next,
      onSave(updated, goNext) {
        if (!access() || activeSet !== s || s.frozen) return;
        const canonical = (value) =>
          JSON.stringify(value, (_, v) =>
            v && typeof v === "object" && !Array.isArray(v)
              ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b)))
              : v,
          );
        const changed = Object.keys(updated).some(
          (k) => k !== "annotationNote" && canonical(i[k]) !== canonical(updated[k]),
        );
        if (changed) GoldReview.invalidate(s, i);
        GoldReview.refreshCount(s);
        Object.assign(i, updated, {
          author: $("#role").value,
          modified: created(),
          annotated: true,
        });
        close();
        refreshSet(i.id + " 特征已保存");
        const target = document.querySelector(`[data-set="mark"][data-n="${i.n}"]`) || $("#set-q");
        target.focus({ preventScroll: true });
        if (goNext && next) mark(next);
      },
    });
  }

  function addCases(kind) {
    const copying = kind === "copy",
      adding = kind === "add";
    const source = copying ? origins(activeSet) : "业务运行与模型生成";
    const candidates = copying
      ? activeSet.source
      : [...records.filter((i) => i.source === "业务运行"), ...GoldSamples.samples()].filter(
          (i) => !adding || !original(activeSet, i.n),
        );
    const form = adding
      ? ""
      : `<label class="field">评测集名称<input id="new-set-name" class="input" maxlength="48" value="${copying ? esc(activeSet.name) + " · 副本" : ""}" placeholder="如门店对账与差异分析"></label>
 <label class="field">描述<input class="input" id="new-set-desc" maxlength="120" value="${copying ? esc(activeSet.description) : ""}" placeholder="这组样本要评什么"></label>
 ${configFields(copying ? activeSet : null)}<label class="field">特征标签<input class="input" id="new-set-tags" placeholder="用逗号分隔，最多 3 个" maxlength="48" value="${copying ? esc(activeSet.tags.join("，")) : ""}"></label>`;
    show(
      adding ? "添加样本" : copying ? "复制为草稿" : "新建评测集",
      form +
        `${copying ? "" : `<label class="field">加入分组<select class="select" id="target-partition">${optionsFor(partitions, split || "待划分")}</select></label><small>同族已有成员时，新增样本自动沿用其分组。</small>`}
 <div class="spread"><h3>候选样本库 · ${source}</h3><span id="set-chosen" class="meta"></span></div>
 ${copying ? "<p>复制题源与特征标注，保留原冻结版本。金标准留在原版本，副本需重新确认。</p>" : ""}
 <div id="set-error" role="alert"></div>
 ${candidates.length ? candidates.map((i) => `<label class="set-check"><input type="checkbox" name="new-set-case" value="${i.n}" ${copying ? "checked" : ""}><span>${esc(i.q)}<small>${i.id} · v1 · ${esc(i.source)} · ${esc(useText(i))} · ${esc(i.difficulty)} · ${esc(i.dept)}</small></span></label>`).join("") : "<p>当前没有可添加的样本。</p>"}`,
      exit() +
        action(
          "save",
          adding ? "添加所选" : "创建草稿",
          "check",
          "primary",
          candidates.length ? "" : "disabled",
        ),
      false,
      adding ? "" : "#new-set-name",
    );
    const checked = () =>
      [...sheet.querySelectorAll('[name="new-set-case"]:checked')].map((el) => Number(el.value));
    const showChosen = () => {
      $("#set-chosen").textContent = "已选 " + checked().length + " / " + candidates.length + " 条";
    };
    sheet.querySelectorAll('[name="new-set-case"]').forEach((el) => (el.onchange = showChosen));
    showChosen();
    const error = (msg, selector) => {
      $("#set-error").innerHTML = notice(msg, "danger");
      $(selector)?.focus();
      $("#set-error").scrollIntoView({ block: "nearest" });
    };
    $('[data-set="save"]').onclick = () => {
      if (!access()) return;
      const name = $("#new-set-name")?.value.trim(),
        description = $("#new-set-desc")?.value.trim();
      const tags = [
        ...new Set(
          ($("#new-set-tags")?.value || "")
            .split(/[,，、]/)
            .map((v) => v.trim())
            .filter(Boolean),
        ),
      ];
      if (!adding) {
        if (!name || library.some((s) => s.name === name))
          return error(
            name ? "评测集名称已存在，请换一个名称。" : "请填写评测集名称。",
            "#new-set-name",
          );
        if (!description) return error("请填写评测集描述。", "#new-set-desc");
        if (!getLabels().length) return error("请至少选择一项评测用途。", '[name="purpose"]');
        if (tags.length > 3) return error("最多选择 3 个特征标签。", "#new-set-tags");
      }
      const ns = checked();
      if (!ns.length) return error("请至少选择一条样本。", '[name="new-set-case"]');
      const items = candidates.filter((i) => ns.includes(i.n));
      if (adding) {
        const target = $("#target-partition").value;
        const members = items.map((i) =>
          member(
            i,
            activeSet.items.find((m) => family(i) === family(m))?.partition || target,
            false,
          ),
        );
        const inherited = members.filter((i) => i.partition !== target).length;
        activeSet.source.push(...structuredClone(items));
        activeSet.items.push(...members);
        GoldReview.refreshCount(activeSet);
        close();
        query = {};
        split = "";
        partitionBar();
        refreshSet(
          "已添加 " +
            items.length +
            " 条样本" +
            (inherited ? "，其中 " + inherited + " 条沿用同族分组" : ""),
        );
        return;
      }
      const s = create(
        "custom-" + library.length,
        name,
        description,
        tags,
        $("#role").value,
        created(),
        items,
        getLabels(),
        $("#new-set-goal").value,
      );
      if (!copying) s.items.forEach((i) => (i.partition = $("#target-partition").value));
      if (copying) {
        s.items = structuredClone(activeSet.items.filter((i) => ns.includes(i.n)));
        s.method = activeSet.method;
        s.materials = structuredClone(activeSet.materials);
        for (const m of Object.values(s.materials || {})) delete m.approved;
      }
      library.unshift(s);
      clearCatalog();
      close();
      location.hash = "sets/" + s.id;
    };
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-set]");
    if (!b || !access() || currentTab !== "sets") return;
    const k = b.dataset.set;
    if (k === "purpose") {
      listPurpose = b.dataset.purpose;
      cards();
      return;
    }
    if (k === "quota") return quota();
    if (k === "labels") return editLabels();
    if (k === "partition") return manageSplits();
    if (k === "slice") {
      split = b.dataset.slice;
      document
        .querySelectorAll("#partitions [data-slice]")
        .forEach((el) => el.setAttribute("aria-pressed", split === el.dataset.slice));
      $("#partitions small").textContent = partitionHint();
      refreshSet();
      return;
    }
    if (k === "new" || k === "copy" || k === "add") return addCases(k);
    if (k === "clear-list") {
      clearCatalog();
      catalog();
      $("#set-search").focus();
      return;
    }
    if (!activeSet) return;
    if (k === "clear" || k === "remove") {
      if (k === "clear") query = {};
      else delete query[b.dataset.k];
      refreshSet();
      $("#set-q").focus({ preventScroll: true });
    }
    if (k === "more") {
      expanded = !expanded;
      $(".set-filter-extra").hidden = !expanded;
      b.textContent = expanded ? "收起筛选" : "更多筛选";
      b.setAttribute("aria-expanded", expanded);
    }
    const i = activeSet.items.find((x) => x.n === Number(b.dataset.n));
    if (k === "detail" && i) view(i);
    if (k === "mark" && i) mark(i);
  });
  function render(id, view) {
    if (!library) reset();
    Distribution.reset();
    split = "";
    activeSet = library.find((s) => s.id === id);
    query = {};
    expanded = false;
    if (!id) return catalog();
    if (!activeSet) {
      $("#page").innerHTML = blank("未找到该评测集", '<a href="#sets">返回评测集</a>', "folder");
      return;
    }
    if (view === "gold") return GoldReview.render(activeSet, location.hash.split("/")[3]);
    detailPage();
  }
  return { render, reset };
})();

window.evalLesson = {
  home: "sets",
  pages: { sets: SetsUI.render },
  profile: (n) => SampleProfiles.get(n),
  dispose: () => {
    Distribution.dispose();
    GoldReview.dispose();
  },
  reset: SetsUI.reset,
};
