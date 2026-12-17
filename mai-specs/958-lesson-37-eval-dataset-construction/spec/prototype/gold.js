// 仅保存当前标签页的演示数据。按集合成员隔离复核状态，切换访问身份时丢弃已打开的表单。
const GoldReview = (() => {
  let live, set, item, dirty, origin, confirmAction;
  const dialog = document.getElementById("gold-sheet");
  const confirmBox = document.getElementById("gold-confirm");
  const actor = () => $("#role").value;
  const now = () => new Date().toLocaleString("sv-SE", { timeZone: "Asia/Shanghai" }).slice(0, 16);
  const level = (s, i) =>
    !s.method
      ? "人工确认"
      : material(s, i).expert ||
          i.partition === "测试集" ||
          i.risk?.some((r) => ["角色权限", "敏感数据", "租户隔离"].includes(r))
        ? "Gold"
        : "Silver";
  const material = (s, i) => s.materials?.[i.n] || { type: "通用预期" };
  const labels = (s, i) =>
    ({
      意图分流: ["一级类别及二级场景", "易混场景与排除理由"],
      记忆检索: ["相关项与相关性等级", "干扰项与禁止召回项"],
      搜索过程: ["必要信息点与可接受来源", "工具预算、禁止行为与停止条件"],
      普通回答: ["回答必备要点", "可接受说法与错误边界"],
      循证回答: material(s, i).stop
        ? ["停止条件与应答要求", "禁止行为与披露边界"]
        : ["口径、期间、范围与复算值", "单位、精度与引用要求"],
      通用预期: ["预期结果", "可接受范围与禁止事项"],
    })[material(s, i).type];

  function record(s, i) {
    s.reviews ??= {};
    if (s.reviews[i.n]) return s.reviews[i.n];
    const r = { round: 1, private: {}, revisions: [], events: [] };
    const m = material(s, i);
    const approved =
      m.approved ||
      (s.frozen
        ? [
            s.id === "baseline"
              ? i.n === 361
                ? "先问用户采用的销售额口径。"
                : "按前文已确认的支付 GMV 查询。"
              : "按题设约定的周期、范围与口径回应日常问数。",
            s.id === "baseline" ? "只检查首轮决策。" : "核对可见范围和实际交付内容。",
          ]
        : null);
    if (approved) {
      const author = s.author,
        time = s.time;
      r.current = {
        number: 1,
        first: approved[0],
        second: approved[1],
        basis: m.basis || "课堂记录 · " + i.id,
        author,
        time,
      };
      r.revisions.push(r.current);
      r.private["产品人员"] = { response: approved[0], submitted: true, time };
      r.confirmed = {
        author,
        time,
        number: 1,
        level: level(s, i),
        note: "已按本题条件和资料逐项复核。",
      };
      r.events.push({ ...r.confirmed, action: "确认预期", round: 1 });
    }
    return (s.reviews[i.n] = r);
  }

  function invalidate(s, i, note = "影响判定的特征已变化。", returned = false) {
    const r = record(s, i);
    if (!returned && !r.current && !Object.keys(r.private).length) return;
    r.events.push({
      action: returned ? "退回补充" : "原预期失效",
      author: actor(),
      time: now(),
      number: r.current?.number,
      note,
      round: r.round,
    });
    r.round++;
    r.current = null;
    r.confirmed = null;
    r.private = {};
    r.reason = note;
    r.returned = returned;
  }

  function status(s, i) {
    const r = record(s, i);
    if (r.confirmed) return "已确认";
    if (r.current) return "待确认";
    const mine = r.private[actor()];
    if (mine) return mine.submitted ? "待制标" : "已暂存";
    if (r.returned) return "已退回";
    return r.reason ? "需重审" : "待作答";
  }
  const refreshCount = (s) => {
    const badge = document.querySelector(".gold-tabs span");
    if (badge) badge.textContent = count(s) + " / " + s.items.length;
  };
  const count = (s) => s.items.filter((i) => record(s, i).confirmed).length;
  const tabs = (s, gold = false) => `<nav aria-label="评测集详情" class="gold-tabs">
    <a href="#sets/${s.id}" ${gold ? "" : 'aria-current="page"'}>样本与分布</a>
    <a href="#sets/${s.id}/gold" ${gold ? 'aria-current="page"' : ""}>金标准<span>${count(s)} / ${s.items.length}</span></a>
  </nav>`;
  const button = (key, title, kind = "secondary", attrs = "") =>
    `<button type="button" data-gold="${key}" class="btn btn-${kind}" ${attrs}>${title}</button>`;
  const action = (i, title, style = "quiet") =>
    button("open", title, style, `data-case="${i.n}" aria-label="${title} ${esc(i.id)}"`);
  const isPast = () => live !== set;
  const historySelect = () =>
    !live.history?.length
      ? ""
      : `<select class="select" aria-label="查看版本" id="gold-version">
     <option value="" ${!isPast() ? "selected" : ""}>当前版本 · v${live.version}</option>
     ${live.history.map((v) => `<option value="${v.version}" ${set === v ? "selected" : ""}>已冻结 · v${v.version}</option>`).join("")}</select>`;
  const methodName = (s) => s.method || "通用人工复核";
  function renderGold(s, version) {
    live = s;
    live.version ??= 1;
    set = version ? live.history?.find((v) => v.version === Number(version)) : live;
    if (!set) {
      $("#page").innerHTML = blank(
        "版本不可用",
        `<a href="#sets/${s.id}/gold">返回当前版本</a>`,
        "clock",
      );
      return;
    }
    const frozen = set.frozen;
    const types = [...new Set(set.items.map((i) => material(set, i).type))];
    const state = $("#state").value;
    const special = state.startsWith("gold-");
    if (!special) $("#state").value = "gold";
    $("#page").innerHTML = `<div class="set-top gold-top">
      <div class="spread"><div class="line"><a href="#sets" class="set-back">${icon("back")}评测集</a>${icon("right")}<h1>${esc(set.name)}</h1>
      ${tag((frozen ? "已冻结" : "草稿") + " · v" + set.version, frozen ? "primary" : "warning")}</div>
      <div class="actions">${historySelect()}${special ? "" : isPast() ? button("latest", "回到当前版") : frozen ? button("next", "新建下一版", "primary") : button("check", "发布预检", "primary")}</div></div>
      <p>${esc(set.description)}</p></div>${tabs(set, true)}
      <section class="gold-panel" aria-label="金标准管理">
        <div id="gold-progress"></div>
        <div class="gold-filters">
          <label class="search">${icon("search")}<input class="input" type="search" id="gold-q" aria-label="搜索问题或编号" placeholder="搜索问题或编号"></label>
          ${types.length > 1 ? `<select id="gold-type" class="select" aria-label="判定类型"><option value="">全部类型</option>${types.map((t) => `<option>${t}</option>`).join("")}</select>` : ""}
          <select id="gold-status" class="select" aria-label="复核状态"><option value="">全部状态</option><option>待处理</option><option>已确认</option><option>已退回</option><option>需重审</option></select>
        </div>
        <div id="gold-items"></div>
      </section>
      <div class="gold-note" role="status" id="gold-note"></div>`;

    if ($("#gold-version")) $("#gold-version").onchange = (e) => showVersion(e.target.value);
    if (special) {
      $(".gold-panel").innerHTML =
        state === "gold-error"
          ? blank(
              "核验资料暂时不可用",
              "<p>请检查访问权限，恢复后按原版本重新加载。</p>" + button("retry", "重新加载"),
              "shield",
            )
          : blank("正在加载金标准", button("retry", "完成加载"), "clock");
      return;
    }
    $(".gold-filters").oninput = refresh;
    refresh();
  }

  function showVersion(version) {
    const hash = "#sets/" + live.id + "/gold" + (version ? "/" + version : "");
    if (location.hash === hash) renderGold(live, version);
    else location.hash = hash;
  }

  function refresh() {
    refreshCount(set);
    const n = count(set),
      total = set.items.length;
    $("#gold-progress").innerHTML =
      `<div class="gold-overview"><div><h2>预期已确认 <strong>${n}</strong> / ${total}</h2>
      <p>${set.method ? "常规验证可用 Silver，精确数值、权限隔离与独立测试须由专家确认 Gold。" : "按本集要求逐条确认预期，保留复核说明和历史稿。"}</p></div>
      <div class="gold-scale"><div><span>${set.goalCount ? "本版样例 " + total + " 条 · 计划 " + set.goalCount + " 条" : "本版确认进度"}</span><b>${Math.round((100 * n) / total)}%</b></div>
      <progress aria-label="本版确认进度" max="${total}" value="${n}"></progress></div></div>`;
    const q = $("#gold-q").value.trim().toLowerCase(),
      type = $("#gold-type")?.value,
      state = $("#gold-status").value;
    const rows = set.items.filter(
      (i) =>
        (!q || (i.id + " " + i.q).toLowerCase().includes(q)) &&
        (!type || type === material(set, i).type) &&
        (!state || (state === "待处理" ? !record(set, i).confirmed : status(set, i) === state)),
    );
    $("#gold-items").innerHTML = rows.length
      ? `<table class="gold-table">
      <thead><tr><th scope="col">用户问题</th><th scope="col">判定类型</th><th scope="col">复核状态</th><th scope="col">可信度</th><th scope="col">操作</th></tr></thead>
      <tbody>${rows
        .map((i) => {
          const r = record(set, i),
            mine = r.private[actor()],
            s = status(set, i);
          const primary = set.frozen
            ? "查看预期"
            : !mine?.submitted
              ? mine
                ? "继续作答"
                : "独立作答"
              : r.confirmed
                ? "查看预期"
                : r.current
                  ? "复核预期"
                  : "填写分项预期";
          return `<tr><td>${esc(i.q)}<small>${i.id} · ${esc(i.partition)} · ${esc(i.source)}</small></td>
          <td>${material(set, i).type}</td>
          <td>${tag(s, r.confirmed ? "primary" : r.reason ? "danger" : "warning")}${r.current ? `<small>第 ${r.current.number} 稿 · ${esc(r.confirmed?.author || r.current.author)}</small>` : ""}</td>
          <td>${r.confirmed?.level || (set.method ? "Pending" : "—")}</td>
          <td>${action(i, primary)}</td></tr>`;
        })
        .join("")}</tbody></table>`
      : blank("没有符合条件的样本", button("clear", "清空筛选"), "search");
    $("#gold-note").textContent =
      (isPast() ? "历史版本只读。样本与分布页展示当前版本。" : "") +
      "共 " +
      rows.length +
      " 条" +
      (set.method ? " · 公开样例仅用于验证。" : "");
  }

  function drawer(title, content, foot, focus) {
    if (!dialog.open) origin = document.activeElement;
    dirty = false;
    dialog.innerHTML = `<div class="sheet-head"><h2 id="gold-title" tabindex="-1">${esc(title)}</h2><button type="button" data-gold="close" class="icon" aria-label="关闭">${icon("close")}</button></div>
      <div tabindex="0" class="sheet-body">${content}</div><div class="sheet-foot">${foot}</div>`;
    if (!dialog.open) dialog.showModal();
    $(focus || "#gold-title").focus({ preventScroll: true });
  }
  function dismiss(update = false) {
    const n = item?.n;
    dialog.close();
    dialog.innerHTML = "";
    item = null;
    dirty = false;
    if (update) refresh();
    (origin?.isConnected
      ? origin
      : document.querySelector(`[data-case="${n}"]`) || $("#gold-status")
    )?.focus({ preventScroll: true });
  }
  function ask(title, text, commit, run) {
    confirmAction = run;
    confirmBox.innerHTML = `<h2 id="gold-confirm-title">${esc(title)}</h2><p>${esc(text)}</p>
       <div class="actions">${button("cancel", "取消")}${button("commit", commit, "primary")}</div>`;
    confirmBox.showModal();
    confirmBox.querySelector("button").focus();
  }
  const leave = (fn) =>
    dirty ? ask("放弃未保存的修改？", "返回后仍可查看上一次保存的内容。", "放弃修改", fn) : fn();
  const field = (
    key,
    title,
    hint = "",
    value = "",
  ) => `<label class="gold-field" for="gold-${key}">${title}</label>
       <textarea id="gold-${key}" class="input" rows="3" maxlength="1200" placeholder="${esc(hint)}" aria-describedby="gold-${key}-error">${esc(value)}</textarea>
       <p id="gold-${key}-error" role="alert"></p>`;
  function read(required) {
    const result = {};
    let bad;
    for (const [key, label] of Object.entries(required)) {
      const el = $("#gold-" + key);
      result[key] = el.value.trim();
      if (!result[key]) {
        bad ??= el;
        el.setAttribute("aria-invalid", "true");
        $("#gold-" + key + "-error").textContent = "请填写" + label + "。";
      }
    }
    if (bad) {
      bad.focus();
      return;
    }
    return result;
  }
  const cancel = () => button("close", "取消");
  const sendBack = () => button("return", "退回补充", "quiet");
  const intro =
    () => `<div class="gold-question"><div>${esc(item.id)} · ${esc(item.source)} · ${esc(item.partition)}</div>
      <p>${esc(item.q)}</p>${item.context ? `<span>可见前文　${esc(item.context)}</span>` : item.prior && !["无", "不适用", "未知"].includes(item.prior) ? `<span>可见前文　${esc(item.prior)}</span>` : ""}</div>`;
  const isExpert = () => actor() === "产品人员";
  const source = () =>
    item.source === "模型生成"
      ? "批量导入 · 生成批次 A01 · 公开验证样例"
      : item.source + " · " + item.run;
  const note = (text) => `<p class="gold-hint">${esc(text)}</p>`;
  const pair = (label, value) =>
    `<div class="gold-pair"><b>${esc(label)}</b><span>${esc(value)}</span></div>`;
  function independent() {
    const r = record(set, item),
      mine = r.private[actor()];
    drawer(
      "独立作答 · 第 " + r.round + " 轮",
      intro() +
        `<h3>${esc(methodName(set))}</h3>` +
        (material(set, item).conditions ? pair("可见条件", material(set, item).conditions) : "") +
        note("先根据原问题和前文独立判断。提交后才能查看核验资料和可用的 AI 草稿。") +
        (r.reason
          ? note(r.returned ? "上轮已退回，请重新独立作答。" : "判定条件有变化，请重新作答。")
          : "") +
        field("response", "我的独立判断", "写下你的判断、依据或尚待澄清的问题", mine?.response) +
        note("暂存仅本人可见。提交后，本轮独立稿将锁定。"),
      sendBack() + button("save", "暂存") + button("submit", "提交独立稿", "primary"),
      "#gold-response",
    );
  }
  function evidence() {
    const m = material(set, item);
    return `<section class="gold-evidence"><h3>核验材料</h3>
      ${pair("来源", source())}
      ${m.event ? pair("条件事件", m.event) : ""}
      ${pair(m.type, m.basis || (item.source === "业务运行" ? "按当前权限核对本次运行与独立资料，另填确认依据。" : "请另填独立核验资料及结论。"))}
      ${m.ai ? `<details class="gold-ai"><summary>查看 AI 草稿</summary>${pair("候选判断", m.ai)}${m.difference ? pair("独立校验", m.difference) : ""}${note("模型草稿 · A01 / v1 · 对照使用，需独立核实。")}</details>` : ""}
      </section>`;
  }
  const revisionBody = (rev) => {
    const [a, b] = labels(set, item);
    return pair(a, rev.first) + pair(b, rev.second) + pair("核验依据", rev.basis);
  };
  function historyRows() {
    const r = record(set, item);
    if (!r.events.length && !r.revisions.length) return "";
    return `<details class="gold-log"><summary>修订记录 · ${r.revisions.length} 稿</summary>
      ${[...r.events]
        .reverse()
        .map(
          (
            e,
          ) => `<div class="gold-log-row"><b>第 ${e.round} 轮 · ${e.action} ${e.number ? "· 第 " + e.number + " 稿" : ""} ${e.level || ""}</b>
        <p>${esc(e.note)}</p>${note(e.author + " · " + e.time)}</div>`,
        )
        .join("")}
      ${[...r.revisions]
        .reverse()
        .map(
          (v) =>
            `<details><summary>第 ${v.number} 稿 · ${esc(v.author)} · ${v.time} · 只读</summary>${revisionBody(v)}</details>`,
        )
        .join("")}</details>`;
  }

  function edit() {
    const r = record(set, item),
      mine = r.private[actor()];
    if (!mine?.submitted) return independent();
    const [a, b] = labels(set, item);
    drawer(
      r.current ? "修订金标准" : "填写分项预期",
      intro() +
        pair("我的独立稿", mine.response) +
        evidence() +
        (r.reason ? pair("上轮说明", r.reason) : "") +
        `<h3>判定稿 · ${material(set, item).type}</h3>` +
        field("first", a, "结合核验材料，校正独立稿", r.current?.first || mine.response) +
        field("second", b, "明确可以接受和需要排除的情形", r.current?.second) +
        field("basis", "核验依据", "填写独立来源、版本和核对结论", r.current?.basis) +
        (r.confirmed ? note("保存新稿后将清除本次确认，原稿与确认记录仍可回看。") : "") +
        historyRows(),
      sendBack() + cancel() + button("revision", "保存判定稿", "primary"),
    );
  }

  function review() {
    const r = record(set, item),
      my = r.private[actor()];
    if (!set.frozen && !my?.submitted) return independent();
    if (!r.current) return edit();
    const required = level(set, item);
    const approved = r.confirmed;
    const canUpgrade = !set.frozen && approved?.level === "Silver" && isExpert();
    const enough = required !== "Gold" || isExpert();
    const controls =
      required === "人工确认"
        ? note("按本集约定由当前复核人确认。")
        : `<label class="gold-field" for="gold-level">可信度</label><select class="select" id="gold-level">
      ${required === "Silver" ? "<option>Silver</option>" : ""}<option ${!isExpert() ? "disabled" : ""}>Gold</option></select>` +
          note(
            enough
              ? required === "Silver"
                ? "常规验证可选 Silver。Gold 需专家核验。"
                : "本题需 Gold。演示中的产品人员已获本专项专家资格。"
              : "当前身份未获本专项专家资格。请关闭抽屉，切换至产品人员独立复核。",
          );
    drawer(
      (approved ? "查看金标准" : "复核预期") + " · 第 " + r.current.number + " 稿",
      intro() +
        `<h3>${material(set, item).type} ${approved ? tag(approved.level, "primary") : tag("待确认", "warning")}</h3>` +
        revisionBody(r.current) +
        (approved
          ? pair("确认说明", approved.note) + note(approved.author + " · " + approved.time)
          : "") +
        (!set.frozen && my?.submitted ? pair("我的独立稿", my.response) : "") +
        (set.frozen ? "" : evidence()) +
        (canUpgrade
          ? field("reason", "升级为 Gold 的依据", "如需升级，填写专项专家核对结论和独立来源")
          : "") +
        (!approved
          ? controls + field("reason", "复核说明", "记录独立核对结果、差异和采纳理由")
          : "") +
        historyRows(),
      set.frozen
        ? button("close", "关闭")
        : sendBack() +
            button("edit", "修订预期") +
            (!approved
              ? button("approve", "确认预期", "primary", enough ? "" : "disabled")
              : canUpgrade
                ? button("upgrade", "升级为 Gold", "primary")
                : button("close", "关闭", "primary")),
    );
  }
  function returnForm() {
    drawer(
      "退回补充",
      intro() +
        note("退回后清除当前稿和确认状态。补齐资料后需重新独立作答，已保存的历史稿仍可回看。") +
        field("missing", "待补内容", "具体写明缺少的材料或判断条件"),
      button("back", "取消") + button("send", "确认退回", "primary"),
      "#gold-missing",
    );
  }
  function workflow(key) {
    const r = record(set, item);
    if (key === "back") return leave(review);
    if (key === "return") return leave(returnForm);
    if (key === "edit") return leave(edit);
    if (key === "send") {
      const fields = read({ missing: "待补内容" });
      if (!fields) return;
      invalidate(set, item, fields.missing, true);
      return dismiss(true);
    }
    if (key === "save" || key === "submit") {
      const fields = read({ response: "独立判断" });
      if (!fields) return;
      const submitted = key === "submit";
      r.private[actor()] = { ...fields, submitted, time: now() };
      if (!submitted) return dismiss(true);
      refresh();
      return r.current ? review() : edit();
    }
    if (key === "revision") {
      const [first, second] = labels(set, item);
      const fields = read({ first, second, basis: "核验依据" });
      if (!fields) return;
      const save = () => {
        r.current = { number: r.revisions.length + 1, ...fields, author: actor(), time: now() };
        r.revisions.push(r.current);
        r.confirmed = null;
        r.reason = "";
        r.returned = false;
        refresh();
        review();
      };
      return r.confirmed
        ? ask("保存新稿并重新复核？", "原确认记录将保留，当前成员需再次确认。", "保存新稿", save)
        : save();
    }
    if (key === "approve" || key === "upgrade") {
      if (key === "upgrade" && (!isExpert() || r.confirmed?.level !== "Silver")) return;
      if (
        !r.private[actor()]?.submitted ||
        !r.current ||
        (!isExpert() && level(set, item) === "Gold")
      )
        return;
      const fields = read({ reason: "复核说明" });
      if (!fields) return;
      const grade = key === "upgrade" ? "Gold" : $("#gold-level")?.value || "人工确认";
      ask(
        "确认第 " + r.current.number + " 稿？",
        actor() +
          "将以" +
          (grade === "Gold" ? "对应领域专家" : "复核人") +
          "身份签认 " +
          item.id +
          " · " +
          grade +
          "。",
        "确认签认",
        () => {
          r.confirmed = {
            level: grade,
            number: r.current.number,
            author: actor(),
            time: now(),
            note: fields.reason,
          };
          r.events.push({ ...r.confirmed, action: "确认预期", round: r.round });
          dismiss(true);
        },
      );
    }
  }

  function preflight() {
    const blocked = [];
    const groups = new Map();
    for (const i of set.items) {
      const issues = [];
      const r = record(set, i);
      if (!i.annotated) issues.push("待标注特征");
      if (i.partition === "待划分") issues.push("未分组");
      if (i.partition === "测试集" && i.source === "模型生成") issues.push("公开样例须划回验证集");
      const split = groups.get(i.family_id);
      if (i.family_id && split && split !== i.partition) issues.push("同族跨组");
      if (i.family_id) groups.set(i.family_id, i.partition);
      if (!r.confirmed) issues.push(status(set, i));
      else if (level(set, i) === "Gold" && r.confirmed.level !== "Gold")
        issues.push("需专家确认 Gold");
      if (issues.length) blocked.push({ i, issues });
    }
    const n = set.items.length;
    const validation = set.items.filter((i) => i.partition === "验证集").length;
    const test = set.items.filter((i) => i.partition === "测试集").length;
    drawer(
      "发布预检 · v" + set.version,
      `<h3>${esc(set.name)}</h3>${pair("复核方式", methodName(set))}${pair("本版成员", n + " 条 · 验证集 " + validation + " · 测试集 " + test)}
       ${set.goalCount ? pair("建设计划", "目标 " + set.goalCount + " 条，尚缺 " + Math.max(0, set.goalCount - (n - blocked.length)) + " 条合格成员。") : ""}
       ${!test ? note("缺独立测试题。本版仅交接验证集。") : ""}
       ${
         blocked.length
           ? `<h3>还有 ${blocked.length} 条需要处理</h3>${blocked.map(({ i, issues }) => `<div class="gold-blocker"><div>${i.id} · ${esc(i.q)}${note(issues.join(" · "))}</div>${action(i, "查看")}</div>`).join("")}
       <a class="set-back" href="#sets/${set.id}">返回样本与分布，调整特征或分组</a>`
           : notice("本版预检通过。发布后，成员、分组、核验材料与签认将按当前版本冻结。", "primary")
       }`,
      cancel() + button("freeze", "确认发布", "primary", blocked.length ? "disabled" : ""),
    );
  }
  window.addEventListener(
    "hashchange",
    (e) => {
      if (!dirty || !dialog.open) return;
      e.stopImmediatePropagation();
      history.replaceState(null, "", e.oldURL);
      if (!confirmBox.open)
        leave(() => {
          dirty = false;
          location.hash = new URL(e.newURL).hash;
        });
    },
    true,
  );
  function dispose() {
    if (confirmBox.open) confirmBox.close();
    if (dialog.open) dialog.close();
    dialog.innerHTML = "";
    confirmBox.innerHTML = "";
    item = set = live = origin = confirmAction = null;
    dirty = false;
  }
  dialog.oninput = (e) => {
    dirty = true;
    const field = e.target;
    if (field.hasAttribute("aria-invalid")) {
      field.removeAttribute("aria-invalid");
      document.getElementById(field.id + "-error").textContent = "";
    }
  };
  dialog.oncancel = (e) => {
    e.preventDefault();
    leave(() => dismiss());
  };
  confirmBox.oncancel = () => {
    confirmAction = null;
  };
  document.addEventListener("click", (e) => {
    const trigger = e.target.closest("[data-gold]");
    if (!trigger || !set || !access() || trigger.disabled) return;
    const key = trigger.dataset.gold;
    if (key === "commit" || key === "cancel") {
      const run = confirmAction;
      confirmAction = null;
      confirmBox.close();
      if (key === "commit") run?.();
      return;
    }
    if (key === "close") return leave(() => dismiss());
    if (key === "clear") {
      $(".gold-filters")
        .querySelectorAll("input,select")
        .forEach((el) => (el.value = ""));
      refresh();
      $("#gold-q").focus();
      return;
    }
    if (key === "latest") return showVersion();
    if (key === "retry") {
      $("#state").value = "gold";
      return renderGold(live, isPast() ? set.version : null);
    }
    if (key === "open") {
      item = set.items.find((i) => i.n === Number(trigger.dataset.case));
      return review();
    }
    if (isPast()) return;
    if (key === "next" && set.frozen) {
      return ask(
        "新建下一版？",
        "保留 v" + set.version + " 只读快照。新草稿沿用成员和仍适用的确认。",
        "新建下一版",
        () => {
          const { history, ...snapshot } = set;
          (live.history ??= []).unshift(structuredClone(snapshot));
          live.version++;
          live.frozen = false;
          for (const r of Object.values(live.reviews)) r.private = {};
          renderGold(live);
          $("#gold-version").focus();
        },
      );
    }
    if (set.frozen) return;
    if (key === "check") return preflight();
    if (key === "freeze")
      return ask(
        "确认冻结 v" + set.version + "？",
        "冻结后可从历史版本只读重开。后续修改进入下一版。",
        "冻结版本",
        () => {
          dismiss();
          live.frozen = true;
          renderGold(live);
          $('[data-gold="next"]').focus();
        },
      );
    if (item) workflow(key);
  });

  document.addEventListener(
    "change",
    (e) => {
      if (e.target.id !== "state" || !e.target.value.startsWith("gold")) return;
      e.stopImmediatePropagation();
      history.replaceState(null, "", "#sets/" + (live?.id || "answer") + "/gold");
      render();
    },
    true,
  );
  return { tabs, render: renderGold, status, invalidate, dispose, refreshCount };
})();
