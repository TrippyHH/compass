(() => {
  const byId = (id) => document.getElementById(id);
  const search = byId("search-dialog");
  const details = byId("feature-dialog");
  document
    .querySelector("[data-shortcut]")
    .addEventListener("click", () => document.querySelector("[data-search]").click());

  // 阅读器按 Enter 激活首条结果，阻止同一次按键继续触发弹窗的关闭按钮。
  byId("search-input").addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Enter") return;
      if (event.isComposing) event.stopImmediatePropagation();
      else event.preventDefault();
    },
    true,
  );

  function selectTab(tab) {
    for (const item of tab.parentElement.children) {
      const active = item === tab;
      item.tabIndex = active ? 0 : -1;
      item.setAttribute("aria-selected", String(active));
      byId(item.getAttribute("aria-controls")).hidden = !active;
    }
  }
  for (const list of document.querySelectorAll('[role="tablist"]')) {
    const tabs = [...list.children];
    for (const tab of tabs) tab.addEventListener("click", () => selectTab(tab));
    list.addEventListener("keydown", (e) => {
      const i = tabs.indexOf(e.target);
      const target = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (typeof target !== "number") return;
      e.preventDefault();
      const tab = tabs[(target + tabs.length) % tabs.length];
      selectTab(tab);
      tab.focus();
    });
  }
  const core = byId("P0").querySelector(".field-list");
  const stages = [...core.children];
  const fields = [...core.querySelectorAll("[data-field]")];
  const buttons = [...byId("P0").querySelectorAll(".grouping button")];
  // 两种分组复用同一组字段按钮，切回时恢复原来的次序。
  const byStage = stages.map((group) => [group, [...group.querySelectorAll("button")]]);
  const byTopic = Object.entries(Object.groupBy(fields, (field) => field.dataset.group)).map(
    ([name, items]) => {
      const group = stages[0].cloneNode(false);
      const title = document.createElement("strong");
      const count = document.createElement("small");
      count.textContent = String(items.length);
      title.append(name + " ", count);
      group.append(title, document.createElement("div"));
      return [group, items];
    },
  );
  for (const button of buttons)
    button.addEventListener("click", () => {
      for (const other of buttons) other.setAttribute("aria-pressed", String(other === button));
      const groups = button.id === "by-stage" ? byStage : byTopic;
      for (const [group, items] of groups) group.lastElementChild.replaceChildren(...items);
      core.replaceChildren(...groups.map(([group]) => group));
    });

  function openDetail(section) {
    for (const item of details.querySelectorAll("section")) item.hidden = item !== section;
    byId("detail-heading").textContent = section.querySelector(".kicker").textContent;
    details.showModal();
    details.scrollTop = 0;
  }
  for (const button of document.querySelectorAll("[data-field]"))
    button.addEventListener("click", () => openDetail(byId("field-" + button.dataset.field)));

  // 先切到匹配的题设，或在当前位置展开字段，保留正文的阅读位置。
  function reveal(id) {
    const node = byId(id);
    if (node?.parentElement === details) {
      search.close();
      openDetail(node);
      return true;
    }
    if (node?.getAttribute("role") === "tabpanel")
      selectTab(byId(node.getAttribute("aria-labelledby")));
    return false;
  }
  window.addEventListener(
    "click",
    (event) => {
      const link = event.target.closest("a[href^='#']");
      if (link && reveal(link.hash.slice(1))) {
        event.preventDefault();
        event.stopPropagation();
      }
    },
    true,
  );
  window.addEventListener("hashchange", () => reveal(location.hash.slice(1)), true);
  if (location.hash) reveal(location.hash.slice(1));
  window.addEventListener(
    "keydown",
    (event) => {
      if (details.open && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k")
        details.close();
    },
    true,
  );

  const form = document.querySelector(".coverage");
  const result = form.querySelector("output");
  function calculate() {
    const [total, excluded, known] = [...form.querySelectorAll("input")].map(
      (input) => input.valueAsNumber,
    );
    const applicable = total - excluded;
    let warning = "";
    if (![total, excluded, known].every((n) => Number.isSafeInteger(n) && n >= 0))
      warning = "请填写非负整数";
    else if (excluded > total) warning = "不适用数超过了样本数";
    else if (known > applicable) warning = "已知数超过了适用数（" + applicable + "）";
    result.classList.toggle("invalid", Boolean(warning));
    if (warning) {
      result.textContent = warning;
      return;
    }
    const ratio = document.createElement("strong");
    ratio.textContent =
      total === 0
        ? "暂无样本"
        : applicable === 0
          ? "不适用"
          : Number(((known / applicable) * 100).toFixed(1)) + "%";
    result.replaceChildren(
      ratio,
      document.createTextNode("适用 " + applicable + " 题 · 缺失 " + (applicable - known) + " 题"),
    );
  }
  form.addEventListener("input", calculate);
  form.addEventListener("submit", (e) => e.preventDefault());
  form.querySelector("button").addEventListener("click", () => {
    form.reset();
    calculate();
  });
  calculate();
})();
