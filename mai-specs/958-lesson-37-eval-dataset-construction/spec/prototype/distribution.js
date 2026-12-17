// 评测集详情中的分布随当前筛选结果重算。每条样本对同一类别只贡献一次。
const Distribution = (() => {
  const defaults = ["uses", "difficulty", "risk"];
  const titles = ["业务分布", "样本构成", "能力与风险"];
  let chosen = [...defaults];
  let chart, observer;

  function column(key) {
    if (["difficulty", "mode", "skillSource", "device", "entry", "model"].includes(key)) return 1;
    if (key.endsWith("_dependency") || ["risk", "skill", "subsystems", "environment"].includes(key))
      return 2;
    return 0;
  }

  function fillOptions(select, index) {
    // 主图、专项分析与明细筛选共用第 36 课的维度目录。
    for (const [title, keys] of [...coreGroups, ["专项分析", specialtyKeys]]) {
      const found = keys.filter((key) => column(key) === index);
      if (!found.length) continue;
      const group = document.createElement("optgroup");
      group.label = title;
      for (const key of found) group.append(new Option(filters[key][0], key));
      select.append(group);
    }
    select.value = chosen[index];
  }

  function summarize(items, key) {
    const counts = new Map();
    // 难度按 L1 到 L4 的固有顺序排列，保留缺少样本的级别。
    if (key === "difficulty")
      for (const level of filters.difficulty[2]) if (level !== unknown) counts.set(level, 0);
    for (const item of items) {
      for (const name of SetFeatures.values(item, key))
        counts.set(name, (counts.get(name) || 0) + 1);
    }
    const rows = Array.from(counts, ([name, value]) => ({
      name,
      value,
      share: (100 * value) / items.length,
    }));
    return key === "difficulty" ? rows : rows.sort((a, b) => b.value - a.value);
  }

  function drawList(container, key, rows, onFilter) {
    container.replaceChildren();
    for (const { name, value, share, color } of rows) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "dist-row";
      const percent = share > 0 && share < 0.5 ? "<1%" : Math.round(share) + "%";
      const label = filters[key][0];
      button.disabled = value === 0;
      button.title = value ? `筛选${label} · ${name}` : `${name} 暂无样本`;
      button.setAttribute("aria-label", `${button.title}，${value} 条，占 ${percent}`);
      button.onclick = () => onFilter(key, name);
      button.innerHTML = `<span class="dist-name"></span><span class="dist-track" aria-hidden="true"></span>
        <strong>${value}</strong><span class="dist-pct">${percent}</span>`;
      button.firstElementChild.textContent = name;
      button.style.setProperty("--dist-share", share + "%");
      if (color || name === "未知")
        button.style.setProperty("--dist-fill", color || "var(--dist-unknown)");
      container.append(button);
    }
  }

  // 离线原型使用 SVG 环形图，图例按钮与常规视图共用。
  function drawOfflineRing(container, rows, filter) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 100 100");
    let start = 0;
    for (const { name, share, color } of rows) {
      const arc = document.createElementNS(ns, "circle");
      arc.setAttribute("cx", "50");
      arc.setAttribute("cy", "50");
      arc.setAttribute("r", "41");
      arc.setAttribute("pathLength", "100");
      arc.setAttribute("fill", "none");
      arc.setAttribute("stroke", color);
      arc.setAttribute("stroke-width", "14");
      arc.setAttribute("stroke-dasharray", `${share === 100 ? 100 : share * 0.985} 100`);
      arc.setAttribute("transform", `rotate(${3.6 * start - 90} 50 50)`);
      arc.onclick = () => filter(name);
      svg.append(arc);
      start += share;
    }
    container.append(svg);
  }

  function drawRing(panel, items, key, onFilter) {
    dispose();
    const colors = getComputedStyle(panel);
    const rows = summarize(items, key);
    for (const row of rows) {
      const swatch =
        row.name === unknown
          ? "unknown"
          : ["L1", "L2", "L3", "L4", "extra"][filters[key][2].indexOf(row.name)];
      row.color =
        colors.getPropertyValue("--dist-" + swatch).trim() ||
        colors.getPropertyValue("--dist-unknown").trim();
    }
    drawList(panel.querySelector(".dist-legend"), key, rows, onFilter);
    panel.querySelector(".dist-total").textContent = items.length;
    const ring = panel.querySelector(".dist-ring");
    ring.setAttribute(
      "aria-label",
      `${filters[key][0]}，共 ${items.length} 条样本，` +
        rows.map((row) => row.name + " " + row.value + " 条").join("，"),
    );
    const filter = (name) => onFilter(key, name);
    const slices = rows.filter((row) => row.value > 0);
    ring.replaceChildren();
    if (!window.echarts) return drawOfflineRing(ring, slices, filter);
    chart = window.echarts.init(ring, null, { renderer: "svg" });
    chart.setOption({
      animation: false,
      series: [
        {
          type: "pie",
          radius: ["68%", "96%"],
          label: { show: false },
          emphasis: { scale: false },
          itemStyle: {
            borderWidth: slices.length > 1 ? 2 : 0,
            borderColor: colors.getPropertyValue("--surface").trim(),
          },
          data: slices.map(({ name, value, color }) => ({ name, value, itemStyle: { color } })),
        },
      ],
    });
    chart.on("click", ({ name }) => filter(name));
    observer = new ResizeObserver(() => chart?.resize());
    observer.observe(ring);
  }

  function dispose() {
    observer?.disconnect();
    chart?.dispose();
    observer = chart = null;
  }

  function drawMatrix(details, items, onFilter) {
    // 横纵轴复用标注字典，保留 0 样本的组合。有缺项时再补未知行、列。
    const scenes = new Set(sceneLabels);
    const capabilities = new Set(filters.subsystems[2].filter((name) => name !== unknown));
    const counts = new Map();
    for (const item of items) {
      const scene = primaryScene(item);
      scenes.add(scene);
      if (!counts.has(scene)) counts.set(scene, new Map());
      const row = counts.get(scene);
      for (const capability of SetFeatures.values(item, "subsystems")) {
        capabilities.add(capability);
        row.set(capability, (row.get(capability) || 0) + 1);
      }
    }
    details.innerHTML = `
      <summary><span>主场景 × 核心子系统</span><small></small></summary>
      <div class="dist-key">
        <span>每条样本只按主场景归类，可覆盖多个子系统。点击数字联合筛选。未知项不计入组合数。</span>
        <span class="dist-zero">0</span><span class="dist-one">1</span><span class="dist-few">2–4</span><span class="dist-many">≥ 5</span>
      </div>
      <table aria-label="主场景与核心子系统的样本分布"><thead></thead><tbody></tbody></table>`;
    const table = details.querySelector("table");
    function heading(row, label, scope) {
      const th = document.createElement("th");
      th.scope = scope;
      th.textContent = label;
      row.append(th);
    }
    const header = table.tHead.insertRow();
    heading(header, "主场景", "col");
    for (const capability of capabilities) heading(header, capability, "col");
    let covered = 0;
    for (const scene of scenes) {
      const tr = table.tBodies[0].insertRow();
      heading(tr, scene, "row");
      for (const capability of capabilities) {
        const n = counts.get(scene)?.get(capability) || 0;
        const td = tr.insertCell();
        if (!n) {
          td.textContent = "0";
          td.className = "dist-zero";
          continue;
        }
        if (scene !== "未知" && capability !== "未知") covered++;
        const button = document.createElement("button");
        button.type = "button";
        button.className = n === 1 ? "dist-one" : n < 5 ? "dist-few" : "dist-many";
        button.textContent = n;
        button.title = `筛选${scene} × ${capability}，${n} 条样本`;
        button.setAttribute("aria-label", button.title);
        button.onclick = () => onFilter("primaryScene", scene, "subsystems", capability);
        td.append(button);
      }
    }
    details.querySelector("small").textContent = `专项矩阵 · ${covered} 种组合有样本`;
  }

  function mount(items, onFilter) {
    dispose();
    const root = document.getElementById("distributions");
    if (!items.length) {
      root.innerHTML = '<div class="dist-empty" role="status">暂无样本可统计</div>';
      return;
    }
    root.innerHTML = `
      <div class="dist-panel">
        <div class="dist-charts"></div>
        <div class="dist-foot">
          <details class="dist-matrix"></details>
          <small>业务场景含主次场景，多标签占比可重叠</small>
        </div>
      </div>`;
    const charts = root.querySelector(".dist-charts");
    titles.forEach((title, index) => {
      const section = document.createElement("section");
      const donut = index === 1;
      section.innerHTML = `
        <div class="dist-head"><h3>${title}</h3>
          <select class="select" aria-label="${title}维度"></select>
        </div>
        ${
          donut
            ? `<div class="dist-composition">
            <div class="dist-donut">
              <div class="dist-ring" role="img"></div>
              <div class="dist-center" aria-hidden="true"><strong class="dist-total"></strong><small>样本数</small></div>
            </div>
            <div class="dist-list dist-legend"></div>
          </div>`
            : '<div class="dist-list" aria-live="polite"></div>'
        }`;
      charts.append(section);
      const select = section.querySelector("select");
      fillOptions(select, index);
      function draw() {
        const key = select.value;
        chosen[index] = key;
        if (donut) drawRing(section, items, key, onFilter);
        else drawList(section.querySelector(".dist-list"), key, summarize(items, key), onFilter);
      }
      select.onchange = draw;
      draw();
    });
    drawMatrix(root.querySelector(".dist-matrix"), items, onFilter);
  }
  function reset() {
    dispose();
    chosen = [...defaults];
  }
  return { mount, dispose, reset };
})();
