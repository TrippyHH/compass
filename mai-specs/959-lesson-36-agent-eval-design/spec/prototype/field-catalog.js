const FieldCatalog = (() => {
  const { registry, levels, feasibility, coverageStates, dictionaryVersion } = EvalRegistry;

  const capabilities = { filterable: "筛选", aggregatable: "分布", annotatable: "标注" };
  const grade = (level) =>
    tag(
      level + " " + levels[level][0],
      level === "P0" ? "primary" : level === "P1" ? "warning" : "muted",
    );
  // 从当前工作区的离线记录汇总，读取和候选库相同的字段，不受列表筛选与展示条数限制。
  const localKeys = {
    device_type: "device",
    model_selection: "model",
    metric_terms: "terms",
    scenario_source: "intentSource",
    follow_up: "follow",
    period_given: "hasPeriod",
    scope_given: "hasScope",
    scene_id: "route",
    goal_status: "goal",
    activated_skills: "activated",
    board_created: "created",
    board_published: "published",
    prior_metric: "prior",
    default_metric: "defaultMetric",
    memory_injected: "mem",
    actions: "action",
    first_business_action: "action",
    selected_metric: "selected",
    elapsed_ms: "cost",
    model_calls: "cost",
    root_run: "run",
    task_id: "run",
    revision: "version",
    skills: "skill",
  };
  const perTarget = {
    metric_exists: "exists",
    definition_exists: "defined",
    definition_count: "num",
    executable: "canQuery",
    ambiguous: "amb",
    conflict: "conflict",
    conflict_sources: "conflictWith",
    metric_origin: "word",
  };
  const perQuery = {
    query_reference: "run",
    query_metric: "selected",
    authorization: "auth",
    dispatched_at: "issued",
    query_scope: "period",
    receipt_ref: "received",
    after_stop: "after",
  };
  function samplesFor({ key, level }, item) {
    if (level === "P3") return [undefined];
    if (Object.hasOwn(perTarget, key)) {
      if (!item.checks.length) return [item.related === no ? na : unknown];
      return item.checks.map((c) => c[perTarget[key]]);
    }
    if (Object.hasOwn(perQuery, key)) {
      if (item.action === unknown) return [undefined];
      if (item.action === na || item.askedOnly || item.canceledAfterAsk || item.auth === na)
        return [na];
      if (key === "receipt_ref" && !item.received) return [undefined];
      return key === "query_scope" ? [item.period, item.scope] : [item[perQuery[key]]];
    }
    switch (key) {
      case "scenarios":
        return item.uses.length ? item.uses : [unknown];
      case "skill_selection":
        return [skillChoice(item)];
      case "skill_name":
        return [item.skill === "无" ? na : item.legacy ? undefined : item.skill];
      case "skill_source":
        return [item.skill === "无" ? na : item.skillSource];
      case "activated_skill_name":
        return [item.activated === "无" ? na : item.legacy ? undefined : item.activated];
      case "tenant_id":
      case "workspace_id":
      case "identity":
      case "missing":
      case "creator":
        return [true];
      case "tenant_name":
      case "workspace_name":
        return [item.gap ? undefined : true];
      case "chat_question":
      case "goal_question": {
        if (item.mode === unknown) return [unknown];
        return [(item.mode === "手动 Goal") === (key === "goal_question") ? item.q : na];
      }
      case "visible_metrics":
        return [item.metrics, item.total];
      case "captured_at":
        return [item.gap ? undefined : item.time];
      case "answer_ref":
        return [item.answerPublished ? item.run : na];
      case "result_refs":
        return [item.linkedResult];
      case "links":
        return [item.legacy ? undefined : item.n];
      default:
        return [item[localKeys[key] ?? coreAliases[key] ?? key]];
    }
  }

  const reasonLabels = Object.fromEntries(
    EvalRegistry.valueSets.missing.map(({ value, label }) => [value, label]),
  );
  function snapshot(field) {
    const reasons = { forbidden: 0, expired: 0, not_collected: 0, unknown: 0 };
    let known = 0,
      manual = 0,
      notApplicable = 0;
    for (const item of records) {
      const values = samplesFor(field, item);
      const reason = Object.keys(reasons).find((k) => {
        if (k === "not_collected" && values.some((v) => v == null || (item.gap && v === unknown)))
          return true;
        return values.includes(reasonLabels[k]);
      });
      if (reason) reasons[reason]++;
      else if (values.every((v) => v === na)) notApplicable++;
      else {
        known++;
        if (
          ["scenarios", "scenario_source"].includes(field.key) &&
          item.intentSource === sceneSource.product
        )
          manual++;
      }
    }
    const applicable = records.length - notApplicable;
    const status = !records.length
      ? "empty"
      : !applicable
        ? "na"
        : !known
          ? "missing"
          : manual === known
            ? "manual"
            : known === applicable
              ? "full"
              : "partial";
    return {
      known,
      manual,
      notApplicable,
      applicable,
      missing: applicable - known,
      status,
      reasons,
    };
  }
  const pendingCoverage = () => mode === "coverageLoading" || mode === "coverageError";
  const percentage = (n, base) => Math.round((n / base) * 1000) / 10 + "%";
  const gauge = (n, base) =>
    `<span class="eval-gauge" aria-hidden="true"><i style="width:${(n / base) * 100}%"></i></span>`;
  const state = ({ status }) =>
    `<span class="eval-collection" data-state="${status}">${coverageStates[status]}</span>`;
  function coverageNotice() {
    if (mode === "coverageLoading")
      return `<p class="loading" role="status">${spinner} 正在统计采集覆盖率…</p>`;
    if (mode === "coverageError")
      return `<div class="notice notice-danger" role="alert">${icon("info")}<span>覆盖率统计暂不可用。</span>${btn("重试统计", "retry-coverage")}</div>`;
    const copy = records.length
      ? `当前工作区有 ${records.length} 条可见候选样本。覆盖率按有值样本数 ÷ 适用样本数计算。`
      : "当前工作区暂无可见候选样本。可先查看字段定义，入库后再查看覆盖率。";
    return `<p class="coverage-notice" role="status">${copy}</p>`;
  }
  function columns(row) {
    if (pendingCoverage()) return "<td>—</td><td>—</td>";
    const { known, applicable } = row;
    const rate = applicable
      ? `<div class="eval-rate"><strong>${percentage(known, applicable)}</strong><small>${known} / ${applicable}</small>${gauge(known, applicable)}</div>`
      : "—";
    return `<td>${state(row)}</td><td>${rate}</td>`;
  }
  function coverageDetail(field) {
    if (pendingCoverage()) return coverageNotice();
    const row = snapshot(field);
    const { known, applicable, manual, missing, notApplicable, reasons } = row;
    const rate = applicable
      ? `<span>覆盖率 <strong>${percentage(known, applicable)}</strong>（${known} / ${applicable}）</span>`
      : "";
    const totals = applicable
      ? `${gauge(known, applicable)}<p>有值 ${known} 条（含人工补充 ${manual} 条） · 缺失 ${missing} 条 · 不适用 ${notApplicable} 条</p>`
      : `<p>${notApplicable ? `当前工作区的 ${notApplicable} 条可见样本均不适用。` : "暂无可见候选样本，入库后可查看覆盖率。"}</p>`;
    const details = EvalRegistry.valueSets.missing
      .filter(({ value }) => reasons[value])
      .map(({ value, label }) => {
        const n = reasons[value];
        return `<div><dt>${esc(label)}</dt><dd>${gauge(n, missing)}<span>${n} 条</span><strong>${percentage(n, missing)}</strong></dd></div>`;
      });
    return `<section aria-label="采集状态与覆盖率" class="eval-coverage">
      <div class="eval-coverage-heading"><h3>采集状态</h3>${state(row)}${rate}</div>${totals}
      ${missing ? `<h4>缺失原因分布 <span>占 ${missing} 条缺失样本的比例</span></h4><dl class="eval-reasons">${details.join("")}</dl>` : ""}
      </section>`;
  }
  const filterOptions = (key) =>
    [...new Set(registry.map((field) => field[key]))]
      .map((value) => `<option>${esc(value)}</option>`)
      .join("");
  function matches(field, term) {
    return [
      field.name,
      field.group,
      field.key,
      field.path,
      field.type,
      field.collection,
      field.source,
      field.rule,
      field.question,
      ...field.options.flatMap(({ value, label, description }) => [value, label, description]),
    ].some((text) => text.toLowerCase().includes(term));
  }
  function row(field, core, coverage) {
    const { group, name, path, type, level, source, question, collection, options, dynamic, key } =
      field;
    const preview =
      options
        .slice(0, 2)
        .map(({ label }) => label)
        .join("、") + (options.length > 2 ? `等\u00a0${options.length}\u00a0项` : "");
    const uses = Object.entries(capabilities)
      .filter(([id]) => field[id])
      .map(([, label]) => label)
      .join(" · ");
    return `<tr><td><button type="button" class="link field-link" aria-haspopup="dialog" aria-label="${esc(name)}" data-field="${esc(key)}"><strong>${esc(name)}${icon("right")}</strong><small>${esc(group)}</small><code>${esc(path)}</code></button></td>
      <td>${grade(level)}</td>${columns(coverage)}
      <td>${esc(type)}<small>${dynamic ? "动态选项" : esc(preview)}</small></td>
      <td><div class="field-uses">${uses || "<small>仅查看</small>"}</div></td>
      <td>${core ? esc(question) : `${esc(collection)}<small>${esc(source)}</small>`}</td></tr>`;
  }
  function values(field) {
    if (field.dynamic) {
      let content,
        count = "";
      if (mode === "fieldError")
        content = notice("来源暂不可用，请重试。", "danger") + btn("重试", "retry-options");
      else if (mode === "fieldLoading")
        content = `<p class="loading" role="status">${spinner} 正在加载工作区取值…</p>`;
      else {
        const items = mode === "fieldEmpty" ? [] : poolOptions(field.dynamic);
        count = ` · ${items.length} 项`;
        content = items.length
          ? `<ul class="field-options" aria-label="当前工作区取值">${items.map((value) => `<li class="tag tag-muted">${esc(value)}</li>`).join("")}</ul>`
          : '<p role="status">当前工作区暂无可见取值。</p>';
      }
      return `<section class="section"><h3>当前工作区取值${count}</h3><p class="meta">按当前工作区可见的候选样本去重。${field.dynamic === "skill" ? "技能按名称展示，名称缺失时显示 ID。" : ""}</p>${content}</section>`;
    }
    if (!field.options.length) return "";
    return `<section class="section"><h3>取值列表 · ${field.options.length} 项</h3>
      <div class="table-wrap"><table class="enum-table" aria-label="取值列表">
      <thead><tr><th>编码</th><th>名称</th><th>含义</th></tr></thead><tbody>
      ${field.options.map(({ value, label, description }) => `<tr><td><code>${esc(value)}</code></td><td>${esc(label)}</td><td>${esc(description)}</td></tr>`).join("")}
      </tbody></table></div></section>`;
  }
  function open(field, refresh) {
    const {
      name,
      path,
      group,
      level,
      status,
      type,
      question,
      collection,
      source,
      rule,
      filterable,
      aggregatable,
      annotatable,
    } = field;
    show(
      esc(name),
      `<div class="field-details">
      <code>${esc(path)}</code>
      <div class="field-meta">${esc(group)}${grade(level)}${tag(esc(type))}</div>
      ${coverageDetail(field)}
      ${question ? `<section class="section"><h3>评测问题</h3><p>${esc(question)}</p></section>` : ""}
      ${values(field)}
      <section class="section"><h3>采集与使用</h3>${pairs([
        ["采集方式", esc(collection)],
        ["现有来源", esc(source)],
        ["取值规则", esc(rule)],
        ["接入前评审", esc(feasibility[status])],
        ["候选筛选", filterable ? "支持" : "不支持"],
        ["分布统计", aggregatable ? "支持" : "不支持"],
        ["人工标注", annotatable ? "仅在入库预览时补充缺失的业务场景" : "不支持"],
      ])}</section></div>`,
      btn("知道了", "close"),
    );
    const retry = sheet.querySelector('[data-do="retry-options"], [data-do="retry-coverage"]');
    if (retry)
      retry.onclick = () => {
        setMode("default");
        refresh();
        origin = $(`[data-field="${field.key}"]`);
        open(field, refresh);
      };
  }
  function render(id) {
    const ctl = [...Object.entries(levels), ["all", ["全部"]]];
    const stats = new Map(registry.map((field) => [field.key, snapshot(field)]));
    $("#page").innerHTML =
      `<section class="catalog"><div class="heading"><h1>特征字典<span class="count">v${dictionaryVersion}</span></h1>${btn("取值与缺失说明", "dictionary", "book")}</div>
      <div class="spread catalog-bar"><div class="line" role="group" aria-label="评测价值等级">${ctl
        .map(
          ([key, [label]]) =>
            `<button class="btn btn-quiet" type="button" data-level="${key}">${key === "all" ? "全部" : key + " " + label}<span></span></button>`,
        )
        .join("")}</div><span class="meta" id="field-count" role="status"></span></div>
      <p id="level-help"></p>
      <div class="catalog-search">
      <label class="search">${icon("search")}<input type="search" id="field-search" class="input" placeholder="搜索特征、字段或枚举值" aria-label="搜索特征、字段或枚举值"></label>
      <select id="field-group" aria-label="特征分组" class="select"><option value="">全部分组</option>${filterOptions("group")}</select>
      <select id="field-state" aria-label="采集状态" class="select"><option value="">采集状态</option>${Object.entries(
        coverageStates,
      )
        .map(([key, name]) => `<option value="${key}">${name}</option>`)
        .join("")}</select>
      <select id="field-type" aria-label="数据类型" class="select"><option value="">全部类型</option>${filterOptions("type")}</select>
      <select id="field-ability" aria-label="使用能力" class="select"><option value="">全部能力</option>${Object.entries(
        capabilities,
      )
        .map(([key, name]) => `<option value="${key}">支持${name}</option>`)
        .join("")}</select>
      <button type="button" id="catalog-reset" class="btn btn-quiet">清空筛选</button>
      </div><div id="coverage-note"></div><div id="field-rows"></div></section>`;
    const query = $("#field-search"),
      group = $("#field-group"),
      status = $("#field-state"),
      type = $("#field-type"),
      ability = $("#field-ability"),
      selectors = [group, status, type, ability],
      buttons = [...document.querySelectorAll(".catalog [data-level]")];
    let level = id === "all" || Object.hasOwn(levels, id) ? id : "P0";
    function refresh() {
      const term = query.value.trim().toLowerCase();
      $("#coverage-note").innerHTML = coverageNotice();
      status.disabled = pendingCoverage();
      const match = registry.filter(
        (field) =>
          (!group.value || field.group === group.value) &&
          (!status.value || stats.get(field.key).status === status.value) &&
          (!type.value || field.type === type.value) &&
          (!ability.value || field[ability.value]) &&
          (!term || matches(field, term)),
      );
      buttons.forEach((b) => {
        const key = b.dataset.level;
        b.setAttribute("aria-pressed", String(key === level));
        b.querySelector("span").textContent = match.filter(
          (d) => key === "all" || d.level === key,
        ).length;
      });
      const rows = match.filter((d) => level === "all" || d.level === level);
      $("#level-help").textContent =
        levels[level]?.[1] ?? "可按评测价值、分组、类型和使用能力组合筛选。";
      $("#field-count").textContent = "共 " + rows.length + " 项";
      const core = level === "P0";
      $("#field-rows").innerHTML = rows.length
        ? `<div class="table-wrap" tabindex="0" role="region" aria-label="特征价值与采集情况"><table><colgroup><col style="width:20%"><col style="width:82px"><col style="width:88px"><col style="width:128px"><col style="width:16%"><col style="width:128px"><col></colgroup>
        <thead><tr><th>特征 / 字段</th><th>评测价值</th><th>采集状态</th><th>覆盖率</th><th>类型 / 取值</th><th>使用能力</th><th>${core ? "评测问题" : "采集方式 / 来源"}</th></tr></thead><tbody>${rows.map((field) => row(field, core, stats.get(field.key))).join("")}</tbody></table></div>`
        : '<p class="empty-state" role="status">没有符合条件的特征，可切换价值等级或清空筛选查看全部。</p>';
    }
    $("#coverage-note").onclick = (event) => {
      if (!event.target.closest('[data-do="retry-coverage"]') || !access()) return;
      setMode("default");
      refresh();
      query.focus();
    };
    $("#field-rows").onclick = (event) => {
      const trigger = event.target.closest("[data-field]");
      if (!trigger || !access()) return;
      trigger.focus();
      open(fieldByKey.get(trigger.dataset.field), refresh);
    };
    query.oninput = refresh;
    selectors.forEach((selector) => (selector.onchange = refresh));
    function switchTo(key) {
      level = key;
      history.replaceState(null, "", "#dictionary/" + key);
      refresh();
    }
    buttons.forEach((b) => (b.onclick = () => switchTo(b.dataset.level)));
    $("#catalog-reset").onclick = () => {
      selectors.forEach((selector) => (selector.value = ""));
      query.value = "";
      switchTo("all");
      query.focus();
    };
    refresh();
  }
  return { render };
})();
