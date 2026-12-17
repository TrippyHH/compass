// EvalOps 评测集草稿内的逐条标注。所有编辑先留在当次抽屉中。
const Annotate = (() => {
  const groups = {
    business: "场景与难度",
    meaning: "指标与口径",
    ability: "能力与风险",
    special: "专项特征",
    notes: "标注备注",
  };

  const dimensionText = (item) => item.dimensions?.join("、") ?? "";
  const labelOf = (key) => samplingFields[key][0];
  const originalSampling = (record) =>
    Object.entries(samplingFields)
      .filter(([key]) => record[key] != null)
      .map(([key, [label]]) => [
        label,
        (item) => (Array.isArray(item[key]) ? item[key].join("、") || "无" : item[key]),
      ]);

  function source(original) {
    const section = (title, record, fields) => {
      const rows = values(record, fields).map(([key, value]) => [key, esc(value)]);
      return `<h4>${esc(title)}</h4>${pairs(rows)}`;
    };
    const observed = originalSampling(original);
    if (original.family_id) observed.push(["任务族", "family_id"]);
    if (original.dimensions) observed.push(["业务维度", (item) => dimensionText(item) || "无"]);
    return `<details class="mark-source">
      <summary>查看题源${original.source === "模型生成" ? "" : "与实际结果"} · 只读</summary>
      ${observed.length ? section("题源特征", original, observed) : ""}
      ${original.source === "模型生成" ? esc(original.context || "") : section("提问人与使用方式", original, userFields)}
      ${section("问题表达", original, questionFields)}
      ${original.checks.map((c) => section(c.word, c, checkFields)).join("")}
      ${original.source === "模型生成" ? "" : section("实际结果", original, resultFields)}
    </details>`;
  }

  function choices(key, selected = [], hint = "可多选") {
    const [label, , options] = samplingFields[key]
      ? [samplingFields[key][0], null, samplingOptions(key)]
      : filters[key];
    const current = selected?.length ? selected : [unknown];
    return `<fieldset class="mark-options"><legend>${label}<span>${hint}</span></legend>
      ${options.map((v) => `<label><input type="checkbox" name="${key}" value="${esc(v)}" ${current.includes(v) ? "checked" : ""}>${esc(v)}</label>`).join("")}
    </fieldset>`;
  }

  function scenarios(item) {
    const [primary = unknown, ...others] = item.uses;
    return `<div class="mark-grid mark-double">
      ${select("主场景", "primaryUse", primary, filters.uses[2])}
      ${select(labelOf("domain"), "domain", item.domain, samplingOptions("domain"))}
      </div>
      <fieldset class="mark-options" id="mark-secondary">
        <legend>次场景<span>选填，可多选</span></legend>
        ${sceneLabels.map((v) => `<label><input type="checkbox" name="uses" value="${esc(v)}" ${others.includes(v) ? "checked" : ""}>${esc(v)}</label>`).join("")}
      </fieldset>
      <p class="mark-hint" id="mark-no-primary" hidden>选定主场景后可补充次场景。</p>`;
  }

  function difficulty(value) {
    const examples = ["单指标查数", "同比与环比", "销售下滑归因", "周报与改善建议", "待核实"];
    return `<fieldset class="mark-difficulty">
      <legend>任务难度<span>按完成任务所需的理解、规划与执行能力判断</span></legend>
      ${samplingOptions("difficulty")
        .map(
          (v, i) => `<label>
        <input type="radio" name="difficulty" value="${esc(v)}" ${v === (value ?? unknown) ? "checked" : ""}>
        <span>${esc(v)}<small>${examples[i]}</small></span>
      </label>`,
        )
        .join("")}
    </fieldset>`;
  }

  function dependencies(item) {
    const keys = ["tool_dependency", "context_dependency", "memory_dependency", "skill_dependency"];
    return `<section id="mark-ability" class="mark-block">
      <h3>能力与风险</h3>
      <div class="mark-grid mark-double">
        ${keys.map((key) => select(labelOf(key), key, item[key], samplingOptions(key))).join("")}
      </div>
      ${choices("risk", item.risk, "可多选，按任务约束和已知风险标注")}
    </section>
    <section class="mark-block" id="mark-special">
      <details>
        <summary>专项特征<span>期间、范围、分析维度、核心子系统和初始环境</span></summary>
        <div class="mark-grid mark-double">
          ${["hasPeriod", "hasScope"].map((key) => select(filters[key][0], key, item[key])).join("")}
          ${input("分析维度（用顿号分隔，无维度填“无”，留空为未知）", "dimensions", item.dimensions ? dimensionText(item) || "无" : "", "如门店、渠道")}
        </div>
        ${choices("subsystems", item.subsystems, "可多选，标出需要重点验证的子系统")}
        ${choices("environment", item.environment, "以任务开始时的状态为准，可多选")}
      </details>
    </section>`;
  }

  function select(label, key, value, options = filters[key][2]) {
    return `<label>${label}<select name="${key}" class="select">${options.map((v) => `<option ${v === (value ?? unknown) ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>`;
  }

  function input(label, key, value, placeholder) {
    return `<label>${label}<input name="${key}" class="input" value="${esc(value ?? "")}" placeholder="${placeholder}" ${key === "num" ? 'inputmode="numeric"' : ""}></label>`;
  }

  function metric(c, mention) {
    const origin = c.origin ?? (mention === no ? "已知前文" : "本轮原话");
    return `<fieldset class="mark-check">
      <legend>指标</legend>
      <button type="button" data-mark="remove" class="btn btn-quiet">移除指标</button>
      <div class="mark-grid">
        ${input("指标名称", "word", c.word, "如销售额")}
        ${select("指标来源", "origin", origin, ["本轮原话", "已知前文"])}
        ${select(filters.exists[0], "exists", c.exists)}
        ${input("口径数（选填）", "num", c.num === unknown ? "" : c.num, "留空为未知")}
        ${select(filters.defined[0], "defined", c.defined)}
        ${["amb", "conflict", "canQuery"].map((key) => select(filters[key][0], key, c[key])).join("")}
        ${input("冲突来源", "conflictWith", c.conflict === yes ? c.conflictWith : "", "本轮要求、前文约定等")}
      </div>
    </fieldset>`;
  }

  function open({ item, original, setName, hasNext, onSave, isAnnotated }) {
    const marked = isAnnotated ?? item.annotated ?? item.marked;
    const content = `<div class="mark-meta">${esc(setName)} · ${esc(item.id)}@v${esc(item.case_version ?? 1)} ${item.partition ? tag(esc(item.partition)) : ""}${marked ? tag("已载入上次标注", "primary") : tag("待标注")}</div>
      <p class="question">${esc(original.q)}</p>
      <p class="mark-facts"><span>所属部门 <strong>${esc(original.dept)}</strong></span><span>发起模式 <strong>${esc(original.mode)}</strong></span><span>技能选择 <strong>${esc(skillChoice(original))}</strong></span></p>
      ${source(original)}
      <form id="mark-form" novalidate>
        <nav class="mark-nav" aria-label="标注分区">
          ${Object.entries(groups)
            .map(
              ([key, label]) =>
                `<button type="button" data-mark="jump" aria-controls="mark-${key}">${label}</button>`,
            )
            .join("")}
          <button type="button" data-mark="top">回到原问题</button>
        </nav>
        <section class="mark-block" id="mark-business">
          <h3>业务场景与产物</h3>
          ${scenarios(item)}
          ${choices("outputs", item.outputs.split("、"))}
          ${difficulty(item.difficulty)}
        </section>
        <section class="mark-block" id="mark-meaning">
          <h3>问题表达</h3>
          <div class="mark-grid">
            ${["related", "mention", "specified"].map((key) => select(filters[key][0], key, item[key])).join("")}
            ${input("指标原词", "terms", item.mention === yes ? item.terms : "", "多个原词用顿号分隔")}
          </div>
          <section class="section" id="mark-metrics">
          <h3>指标与口径</h3>
          <p class="mark-hint">按提问时可见的目录逐项判断。多个解释仍可成立时标歧义，要求互斥时标冲突。</p>
          <p class="mark-hint" id="mark-count-rule">已知口径数时，0 表示无口径，正数表示有口径。数量未知时留空，单独选择口径是否存在。</p>
          ${original.route === scene ? `<p class="mark-context">可见口径　${esc(original.metrics)}<br>前文已确认　${esc(original.prior)}　·　默认口径　${esc(original.defaultMetric)}</p>` : ""}
          <div id="mark-checks">${item.checks.map((c) => metric(c, item.mention)).join("")}</div>
          <button type="button" class="btn btn-secondary" data-mark="add">${icon("add")}添加指标</button>
          </section>
        </section>
        ${dependencies(item)}
        <section class="mark-block" id="mark-notes">
          <label class="mark-note">标注备注（选填）<textarea class="input" name="annotationNote" rows="2" placeholder="补充判断依据或待核对的信息">${esc(item.annotationNote ?? "")}</textarea></label>
        </section>
        <p id="mark-error" role="alert" hidden></p>
      </form>`;
    const footer = `<span class="push mark-hint">仅更新当前评测集的特征标注</span>
      ${exit()}
      <button type="button" class="btn btn-${hasNext ? "secondary" : "primary"}" data-mark="save">保存标注</button>
      ${hasNext ? `<button type="button" class="btn btn-primary" data-mark="next">保存并下一条${icon("arrow")}</button>` : ""}`;
    show("标注特征", content, footer, true, '#mark-form [name="primaryUse"]');

    const form = $("#mark-form");
    const rows = $("#mark-checks");
    const add = form.querySelector('[data-mark="add"]');
    const field = (key, root = form) => root.querySelector(`[name="${key}"]`);
    const read = (key, root) => field(key, root).value.trim();
    const checked = (key) =>
      [...form.querySelectorAll(`[name="${key}"]:checked`)].map((el) => el.value);
    const error = $("#mark-error");
    const nav = form.querySelector(".mark-nav");
    const body = sheet.querySelector(".sheet-body");
    const links = [...nav.querySelectorAll("[aria-controls]")];
    const primaryUse = field("primaryUse");
    const secondary = [...form.querySelectorAll('[name="uses"]')];
    let previousPrimary = primaryUse.value;
    function activeLink() {
      const top = nav.getBoundingClientRect().bottom + 24;
      const end = body.scrollTop + body.clientHeight >= body.scrollHeight - 1;
      const current = document.activeElement.closest(".mark-block");
      const active = end
        ? (links.find(
            (link) =>
              link.getAttribute("aria-controls") === current?.id &&
              document.activeElement.getBoundingClientRect().bottom > top,
          ) ?? links.at(-1))
        : links.findLast(
            (link) =>
              form.querySelector("#" + link.getAttribute("aria-controls")).getBoundingClientRect()
                .top <= top,
          );
      for (const link of links) {
        if (link === active) link.setAttribute("aria-current", "location");
        else link.removeAttribute("aria-current");
      }
    }
    function jump(id) {
      const section = document.getElementById(id);
      if (id === "mark-special") section.querySelector("details").open = true;
      const target = section.querySelector(
        'input[type="radio"]:checked, input[type="checkbox"], select, textarea',
      );
      target.focus({ preventScroll: true });
      section.scrollIntoView({ block: "start" });
      activeLink();
    }
    body.onscroll = activeLink;
    form.addEventListener("focusin", activeLink);
    activeLink();

    function clearError() {
      const invalid = form.querySelector("[aria-invalid]");
      if (invalid) {
        invalid.removeAttribute("aria-invalid");
        if (["num", "defined"].includes(invalid.name))
          invalid.setAttribute("aria-describedby", "mark-count-rule");
        else invalid.removeAttribute("aria-describedby");
      }
      error.hidden = true;
    }
    function fail(el, message) {
      const details = el.closest("details");
      if (details) details.open = true;
      el.setAttribute("aria-invalid", "true");
      el.setAttribute("aria-describedby", "mark-error");
      (el.closest(".mark-options, label") ?? el).after(error);
      error.textContent = message;
      error.hidden = false;
      el.focus({ preventScroll: true });
      el.scrollIntoView({ block: "center" });
    }
    function syncScenes() {
      const primary = primaryUse.value;
      const pending = primary === unknown;
      $("#mark-secondary").hidden = pending;
      $("#mark-no-primary").hidden = !pending;
      // 把已有次场景调为主场景时，保留原主场景作为次场景。
      const promote = secondary.some((el) => el.value === primary && el.checked);
      for (const el of secondary) {
        el.disabled = pending || el.value === primary;
        if (el.value === primary) el.checked = false;
        if (promote && el.value === previousPrimary && previousPrimary !== primary)
          el.checked = true;
      }
      previousPrimary = primary;
    }
    const validCount = (value) =>
      /^(0|[1-9]\d*)$/.test(value) && Number.isSafeInteger(Number(value));
    function syncCount(row) {
      const num = read("num", row);
      const defined = field("defined", row);
      defined.disabled = validCount(num);
      if (defined.disabled) defined.value = num === "0" ? no : yes;
      for (const input of [field("num", row), defined]) {
        input.setAttribute("aria-describedby", "mark-count-rule");
      }
    }
    function refresh() {
      field("terms").parentElement.hidden = read("mention") !== yes;
      $("#mark-metrics").hidden = read("related") !== yes;
      [...rows.children].forEach((row, index) => {
        const title = `指标 ${index + 1}`;
        row.querySelector("legend").textContent = title;
        row.querySelector("button").setAttribute("aria-label", "移除" + title);
        field("conflictWith", row).parentElement.hidden = read("conflict", row) !== yes;
        syncCount(row);
      });
    }
    function append() {
      rows.insertAdjacentHTML("beforeend", metric({}, read("mention")));
      refresh();
      field("word", rows.lastElementChild).focus();
    }
    form.oninput = ({ target }) => {
      clearError();
      if (target.name === "num") syncCount(target.closest(".mark-check"));
    };
    form.onchange = ({ target }) => {
      if (target === primaryUse) syncScenes();
      if (target.type === "checkbox" && target.checked) {
        const exclusive = (v) =>
          v === unknown || v === "无" || (target.name === "environment" && v === "正常");
        for (const other of form.querySelectorAll(`[name="${target.name}"]`)) {
          if (other !== target && (exclusive(target.value) || exclusive(other.value)))
            other.checked = false;
        }
      }
      if (target.name === "related" && target.value === yes && !rows.children.length) {
        rows.insertAdjacentHTML("beforeend", metric({}, read("mention")));
      }
      refresh();
    };
    form.onclick = (e) => {
      const button = e.target.closest("[data-mark]");
      if (!button) return;
      if (button.dataset.mark === "top") {
        body.querySelector(".mark-source summary").focus({ preventScroll: true });
        body.scrollTop = 0;
        return;
      }
      if (button.dataset.mark === "jump") return jump(button.getAttribute("aria-controls"));
      clearError();
      if (button.dataset.mark === "add") append();
      else if (button.dataset.mark === "remove") {
        button.closest("fieldset").remove();
        refresh();
        add.focus();
      }
    };

    function save(next) {
      clearError();
      const dims = [
        ...new Set(
          read("dimensions")
            .split(/[、，,]/)
            .map((v) => v.trim())
            .filter(Boolean),
        ),
      ];
      if (dims.length > 1 && (dims.includes("无") || dims.includes(unknown)))
        return fail(field("dimensions"), "请填写具体维度，或单独填写“无”或“未知”。");
      const dimensions = !dims.length ? [unknown] : dims[0] === "无" ? [] : dims;
      const uses = primaryUse.value === unknown ? [] : [primaryUse.value, ...checked("uses")];
      const sameScenes =
        uses.length === original.uses.length &&
        uses[0] === original.uses[0] &&
        uses.every((s) => original.uses.includes(s));
      const outputs = checked("outputs");
      if (!outputs.length)
        return fail(field("outputs"), "请选择期望产物，暂时无法判断时可选未知。");
      const mention = read("mention");
      const related = read("related");
      const terms = mention === yes ? read("terms") : mention === no ? "无" : unknown;
      if (mention === yes && ["", "无", unknown].includes(terms))
        return fail(field("terms"), "请填写本轮提到的指标原词。");
      const checks = [];
      if (related === yes) {
        if (!rows.children.length) return fail(add, "请添加至少一个指标，再逐项判断口径。");
        for (const row of rows.children) {
          const c = Object.fromEntries(
            [...row.querySelectorAll("[name]")].map((el) => [el.name, el.value.trim()]),
          );
          const reject = (key, message) => fail(field(key, row), message);
          if (!c.word) return reject("word", "请填写指标名称。");
          if (mention === no && c.origin === "本轮原话")
            return reject("origin", "本轮未提到指标，请确认是否沿用已知前文。");
          if (c.num && c.num !== unknown && !validCount(c.num))
            return reject("num", "请填写非负整数，或留空表示未知。");
          if (c.defined === no && c.canQuery === yes)
            return reject("canQuery", "缺少可用口径，请核对能否直接取数。");
          if (c.conflict === yes && ["", "无", unknown].includes(c.conflictWith))
            return reject("conflictWith", "请填写产生冲突的要求或约定。");
          c.conflictWith = c.conflict === yes ? c.conflictWith : c.conflict === no ? "无" : unknown;
          c.num = c.num || unknown;
          checks.push(c);
        }
      }
      onSave(
        {
          ...item,
          uses,
          intentSource: sameScenes ? original.intentSource : uses.length ? "本集人工标注" : unknown,
          outputs: outputs.join("、"),
          related,
          mention,
          terms,
          dimensions,
          specified: read("specified"),
          hasPeriod: read("hasPeriod"),
          hasScope: read("hasScope"),
          checks,
          ...Object.fromEntries(
            Object.entries(samplingFields).map(([key, [, , multi]]) => {
              if (key === "difficulty") return [key, checked(key)[0] ?? unknown];
              if (!multi) return [key, read(key)];
              const values = checked(key);
              return [key, values.length ? values : [unknown]];
            }),
          ),
          annotationNote: read("annotationNote"),
          annotated: true,
        },
        next,
      );
    }
    form.onsubmit = (e) => {
      e.preventDefault();
      save(false);
    };
    sheet.querySelector('[data-mark="save"]').onclick = () => save(false);
    if (hasNext) sheet.querySelector('[data-mark="next"]').onclick = () => save(true);
    syncScenes();
    refresh();
  }
  return { open };
})();
