(() => {
  const all = document.getElementById("fold-all");
  const panels = [...document.querySelectorAll("details.technical")];
  const search = document.querySelector("[data-search]");
  document.querySelector("[data-shortcut]").addEventListener("click", () => search.click());
  // 检索框自行激活首条结果，避免同次回车继续切换目标的折叠标题。
  document.getElementById("search-input").addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Enter") return;
      if (event.isComposing) event.stopImmediatePropagation();
      else event.preventDefault();
    },
    true,
  );
  // 手机上把协议的输入和响应纵向排列，沿用同一份表头。
  for (const table of document.querySelectorAll(".document table")) {
    const headings = [...table.querySelectorAll("thead th")].map((th) => th.textContent);
    if (headings.length < 3) continue;
    table.classList.add("stacked");
    for (const row of table.tBodies[0].rows) {
      for (const [index, cell] of [...row.cells].entries()) cell.dataset.label = headings[index];
    }
  }
  const update = () => {
    const expanded = panels.every((panel) => panel.open);
    all.setAttribute("aria-expanded", String(expanded));
    all.textContent = expanded ? "收起全部细节" : "展开全部细节";
  };
  for (const panel of panels) panel.addEventListener("toggle", update);
  all.addEventListener("click", () => {
    const expand = all.getAttribute("aria-expanded") === "false";
    for (const panel of panels) panel.open = expand;
    update();
  });
  let previous = [];
  window.addEventListener("beforeprint", () => {
    previous = panels.filter((panel) => !panel.open);
    for (const panel of previous) panel.open = true;
  });
  window.addEventListener("afterprint", () => {
    for (const panel of previous) panel.open = false;
  });
})();

// 从全景图、放大视图或手机列表打开同一个节点。回查时沿一条报告记录逐层向上找。
(() => {
  const byId = (id) => document.getElementById("factory-" + id);
  const steps = JSON.parse(byId("data").textContent);
  const all = Object.keys(steps);
  const review = [
    "report",
    "result",
    "grader",
    "trace",
    "trial",
    "run",
    "version",
    "benchmark",
    "rubric",
    "datasets",
    "pool",
    "feature",
    "events",
    "source",
  ];
  const dialog = byId("dialog");
  const svg = document.querySelector("#figure-0 .diagram-stage > svg");
  svg.setAttribute("role", "group");
  for (const node of svg.querySelectorAll("[data-factory]")) {
    node.setAttribute("role", "button");
    node.setAttribute("tabindex", "0");
    node.setAttribute("aria-label", steps[node.dataset.factory].title);
    node.setAttribute("aria-haspopup", "dialog");
  }
  const pairButtons = byId("pair").querySelectorAll("button");
  function toggleRule(button, expanded) {
    button.setAttribute("aria-expanded", String(expanded));
    const note = document.getElementById(button.getAttribute("aria-controls"));
    note.hidden = !expanded;
    if (expanded) note.scrollIntoView({ block: "nearest" });
  }
  for (const button of pairButtons) {
    button.addEventListener("click", () =>
      toggleRule(button, button.getAttribute("aria-expanded") !== "true"),
    );
  }
  let route = all;
  let index = 0;
  function show(next) {
    index = next;
    const key = route[index];
    const step = steps[key];
    byId("progress").textContent =
      (route === review ? "报告回查" : "评测工厂") + "　" + (index + 1) + " / " + route.length;
    for (const field of ["title", "input", "output", "example"])
      byId(field).textContent = step[field];
    byId("pair").hidden = key !== "report";
    if (key === "report") for (const button of pairButtons) toggleRule(button, false);
    byId("prev").disabled = index === 0;
    byId("next").textContent = index === route.length - 1 ? "完成" : "下一步 →";
    if (!dialog.open) dialog.showModal();
    dialog.querySelector(".factory-page").scrollTop = 0;
    if (document.activeElement === byId("prev") && index === 0) byId("next").focus();
  }
  function open(node) {
    route = node.hasAttribute("data-review") ? review : all;
    show(route.indexOf(node.dataset.factory));
  }
  document.addEventListener("click", (event) => {
    const node = event.target.closest("[data-factory]");
    if (node) open(node);
  });
  document.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.isComposing) return;
    if (dialog.open && !document.getElementById("search-dialog").open) {
      if (event.key === "ArrowRight" && index + 1 < route.length) show(index + 1);
      if (event.key === "ArrowLeft" && index > 0) show(index - 1);
      return;
    }
    if ((event.key === " " || event.key === "Enter") && event.target.matches("g[data-factory]")) {
      event.preventDefault();
      open(event.target);
    }
  });
  byId("prev").addEventListener("click", () => show(index - 1));
  byId("next").addEventListener("click", () =>
    index + 1 < route.length ? show(index + 1) : dialog.close(),
  );
})();
